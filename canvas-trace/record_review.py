"""Publish the completed cross-review for a GitHub pull request."""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import sys
sys.dont_write_bytecode = True  # 대상 저장소에 __pycache__ 생성을 막는다.

MAIN_BRANCH = "main"
MAIN_CHECK_NAME = "canvas-trace/cross-review-main"
OTHER_CHECK_NAME = "canvas-trace/cross-review"
CHECK_NAME = MAIN_CHECK_NAME
REVIEW_ITEMS = (
    "필요한 정본 갱신 반영",
    "필요한 내용만 정본에 반영",
    "코드·캔버스·정본 일치",
)
CONCLUSIONS = {"pass": "success", "fail": "failure", "inconclusive": "action_required"}


def validate_repository(repository: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository) or repository.endswith(("/.", "/..")):
        raise ValueError("repository는 OWNER/REPO 형식이어야 합니다.")


def read_result(path: Path) -> dict:
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError("검토 결과는 JSON 객체여야 합니다.")
    for field in ("repository", "base_ref", "head_sha", "base_sha", "pr_text_sha256", "verdict"):
        if not isinstance(result.get(field), str) or not result[field].strip():
            raise ValueError(f"검토 결과의 {field}를 채워 주세요.")
    repository = result["repository"]
    validate_repository(repository)
    if not re.fullmatch(r"[0-9a-f]{64}", result["pr_text_sha256"]):
        raise ValueError("pr_text_sha256은 64자리 소문자 16진수여야 합니다.")
    if type(result.get("pr_number")) is not int or result["pr_number"] < 1:
        raise ValueError("pr_number는 양의 정수여야 합니다.")
    for field in ("head_sha", "base_sha"):
        if not re.fullmatch(r"[0-9a-f]{40}", result[field]):
            raise ValueError(f"{field}에는 전체 GitHub 커밋 SHA가 필요합니다.")
    if result["verdict"] not in CONCLUSIONS:
        raise ValueError("verdict는 pass, fail, inconclusive 중 하나여야 합니다.")
    evidence = result.get("evidence")
    if not isinstance(evidence, dict) or evidence.keys() != set(REVIEW_ITEMS):
        raise ValueError("evidence에는 문서에 정의된 세 검토 항목이 모두 필요합니다.")
    if any(not isinstance(value, str) or not value.strip() for value in evidence.values()):
        raise ValueError("세 검토 항목의 근거를 모두 채워 주세요.")
    return result


def api(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    request = Request(
        f"https://api.github.com/{path}",
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "canvas-trace",
        },
        method=method,
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def app_jwt(app_id: int, pem: bytes) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    def encode(value: bytes) -> bytes:
        return base64.urlsafe_b64encode(value).rstrip(b"=")

    now = int(time.time())
    header = encode(b'{"alg":"RS256","typ":"JWT"}')
    claims = encode(json.dumps({"iat": now - 60, "exp": now + 480, "iss": str(app_id)}).encode())
    message = header + b"." + claims
    key = serialization.load_pem_private_key(pem, password=None)
    signature = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return (message + b"." + encode(signature)).decode("ascii")


def installation_auth(repository: str, *, read_only: bool = False) -> tuple[int, str]:
    directory = Path(os.environ.get("CANVAS_TRACE_CONFIG_DIR", Path.home() / ".config" / "canvas-trace"))
    config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
    app_id = config.get("app_id") if isinstance(config, dict) else None
    if type(app_id) is not int or app_id < 1:
        raise ValueError("config.json의 app_id는 양의 정수여야 합니다.")
    jwt = app_jwt(app_id, (directory / "review-app.pem").read_bytes())
    installation = api("GET", f"repos/{repository}/installation", jwt)
    permissions = {"pull_requests": "read"}
    if not read_only:
        permissions["checks"] = "write"
    session = api("POST", f"app/installations/{int(installation['id'])}/access_tokens", jwt, {
        "repositories": [repository.split("/")[1]],
        "permissions": permissions,
    })
    return app_id, session["token"]


def fetch_pr(repository: str, number: int, token: str) -> dict:
    pr = api("GET", f"repos/{repository}/pulls/{number}", token)
    if pr["state"] != "open":
        raise ValueError("열린 PR에서만 교차검토할 수 있습니다.")
    title = pr["title"]
    body = "" if pr["body"] is None else pr["body"]
    if not isinstance(title, str) or not isinstance(body, str):
        raise ValueError("PR 제목과 본문은 문자열이어야 합니다.")
    encoded = json.dumps([title, body], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {
        "repository": repository, "pr_number": number, "base_ref": pr["base"]["ref"],
        "head_sha": pr["head"]["sha"], "base_sha": pr["base"]["sha"],
        "title": title, "body": body, "pr_text_sha256": hashlib.sha256(encoded).hexdigest(),
    }


def review_basis(data: dict) -> tuple[str, str, str, str]:
    return data["base_ref"], data["head_sha"], data["base_sha"], data["pr_text_sha256"]


def summary_basis(base: str, digest: str) -> str:
    return f"Base: `{base}`\n\npr_text_sha256: `{digest}`"


def check_name_for_base(base_ref: str) -> str:
    return MAIN_CHECK_NAME if base_ref == MAIN_BRANCH else OTHER_CHECK_NAME


def find_check(
    endpoint: str,
    head: str,
    external_id: str,
    app_id: int,
    token: str,
    check_name: str = MAIN_CHECK_NAME,
) -> dict | None:
    matches = []
    page = 1
    while True:
        query = urlencode({"check_name": check_name, "filter": "all", "per_page": 100, "page": page})
        checks = api("GET", f"{endpoint}/commits/{head}/check-runs?{query}", token)["check_runs"]
        matches.extend(
            check for check in checks
            if check["name"] == check_name and check["head_sha"] == head
            and check["external_id"] == external_id and check["app"]["id"] == app_id
        )
        if len(checks) < 100:
            break
        page += 1
    if len(matches) > 1:
        raise ValueError("동일한 external_id의 검사 결과가 여러 건입니다. 기존 기록을 확인해 주세요.")
    return matches[0] if matches else None


def record_review(result: dict, app_id: int, token: str) -> int:
    repository = result["repository"]
    number = result["pr_number"]
    head = result["head_sha"]
    base = result["base_sha"]
    expected = review_basis(result)
    check_name = check_name_for_base(result["base_ref"])
    endpoint = f"repos/{repository}"
    external_id = f"canvas-trace:{repository.lower()}:{number}:{head}"
    existing = find_check(endpoint, head, external_id, app_id, token, check_name)

    current = review_basis(fetch_pr(repository, number, token))
    stale = current != expected
    conclusion = "action_required" if stale else CONCLUSIONS[result["verdict"]]
    if stale:
        if existing is None or existing["conclusion"] != "success":
            print("[PR 검토] 대상 브랜치, 커밋 또는 PR 제목·본문이 변경됐습니다. 다시 검토해 주세요.", file=sys.stderr)
            return 1
        # Only trust the fixed header, never matching text from reviewer evidence.
        previous = (existing.get("output") or {}).get("summary") or ""
        if previous.split("\n\n", 5)[3:5] == summary_basis(current[2], current[3]).split("\n\n"):
            print("[PR 검토] 오래된 검토 결과를 거부했습니다. 현재 PR의 기존 success를 유지합니다.", file=sys.stderr)
            return 1

    summary = f"PR #{number}\n\n대상 브랜치: `{expected[0]}`\n\nHead: `{head}`\n\n"
    summary += summary_basis(base, expected[3])
    if stale:
        summary += f"\n\n현재 대상: `{current[0]}` / `{current[1]}` / `{current[2]}` / `{current[3]}`. 재검토가 필요합니다."
    summary += "\n\n" + "\n".join(f"- **{key}** — {result['evidence'][key]}" for key in REVIEW_ITEMS)
    payload = {
        "name": check_name,
        "external_id": external_id,
        "status": "completed",
        "conclusion": conclusion,
        "output": {"title": f"PR 교차검토 · {conclusion}", "summary": summary},
    }

    if existing is None:
        check = api("POST", f"{endpoint}/check-runs", token, payload | {"head_sha": head})
    elif (existing["status"], existing["conclusion"], existing["output"]["summary"]) == (
        "completed", conclusion, summary,
    ):
        check = existing
    else:
        check = api("PATCH", f"{endpoint}/check-runs/{int(existing['id'])}", token, payload)

    if (check["name"], check["head_sha"], check["external_id"], check["status"], check["conclusion"]) != (
        check_name, head, external_id, "completed", conclusion,
    ):
        raise ValueError("GitHub에서 기대한 검사 기록을 확인하지 못했습니다.")
    print(f"[PR 검토] #{number} {check_name} {conclusion}: {check['html_url']}")
    advice_reminder = "(pre-push 참고 조언이나 교차검토 중 비차단 제안이 있으면 최종 보고 하단에 '참고 조언'으로 포함하세요.)"
    if conclusion == "success":
        print(f"[PR 검토] 다음 단계: 검토 결과를 채팅(사전 승인 시 새 PR 댓글 1건)으로 공유하고 사람에게 최종 squash 병합 판단을 인계하세요. 사람이 웹 squash 병합 화면의 커밋 본문에 붙여 넣을 인덱스 요약을 text 코드 블록으로 최종 보고에 포함하세요(1~4줄 불릿, 관련 이슈·선행 PR이 있을 때만 빈 줄 뒤 Ref: 추가, 현재 PR 번호는 제목에 자동 부착되므로 생략). {advice_reminder}")
        return 0
    print(f"[PR 검토] 다음 단계: 검토·기록 결과와 다음 조치를 공유하고 병합 단계로 넘기지 마세요. {advice_reminder}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fetch-pr", nargs=2, metavar=("OWNER/REPO", "PR_NUMBER"))
    mode.add_argument("result", nargs="?", help="Path to the review result JSON")
    mode.add_argument("--result-file",
                        help="JSON path or filename under Git's canvas-trace/reviews directory")
    args = parser.parse_args()
    try:
        if args.fetch_pr:
            repository, raw_number = args.fetch_pr
            validate_repository(repository)
            if not re.fullmatch(r"[1-9][0-9]*", raw_number):
                raise ValueError("PR 번호는 양의 정수여야 합니다.")
            number = int(raw_number)
            _, token = installation_auth(repository, read_only=True)
            print(json.dumps(fetch_pr(repository, number, token), ensure_ascii=False))
            return 0
        raw_path = args.result_file or args.result
        path = Path(raw_path)
        if args.result_file and not path.is_absolute() and raw_path not in (".", "..") and "/" not in raw_path and "\\" not in raw_path:
            directory = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-path", "canvas-trace/reviews"],
                text=True,
            ).strip()
            path = Path(directory) / path
        result = read_result(path)
        app_id, token = installation_auth(result["repository"])
        return record_review(result, app_id, token)
    except ModuleNotFoundError as error:
        if error.name != "cryptography":
            raise
        print("[PR 검토] GitHub App 인증용 cryptography가 필요합니다.", file=sys.stderr)
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as error:
        print(f"[PR 검토] 상태 기록 실패: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
