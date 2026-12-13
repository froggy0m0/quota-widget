"""Find or create a GitHub PR after a successful push."""

import argparse
import json
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import quote
import sys
sys.dont_write_bytecode = True  # 대상 저장소에 __pycache__ 생성을 막는다.

# Hook modules also run directly from this directory when invoked by Git.
sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
from canonical_review import repository_root, result_path


DRAFT_REQUIRED = 2
REVIEW_NEXT_STEP = "[PR] 다음 단계: canvas-trace/WORKFLOW.md의 PR 교차검토와 병합 절차를 수행하세요."


def gh_api(endpoint: str, *args: str, payload: dict | None = None) -> object:
    method = "GET" if payload is None else "POST"
    return json.loads(subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", "--method", method, endpoint, *args],
        input=None if payload is None else json.dumps(payload),
        text=True, stderr=subprocess.PIPE, timeout=30,
    ))


def create_pr(repository: str, branch: str, target: str, commit: str, *, title: str, body: str) -> str:
    endpoint = f"repos/{repository}"
    work_ref = f"{endpoint}/git/ref/heads/{quote(branch, safe='/')}"
    target_ref = f"{endpoint}/git/ref/heads/{quote(target, safe='/')}"
    target_commit = gh_api(target_ref)["object"]["sha"]
    if not isinstance(target_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", target_commit):
        raise ValueError("원격 대상 브랜치의 커밋 SHA가 올바르지 않습니다.")
    root = repository_root()
    base = subprocess.check_output(
        ["git", "merge-base", "--", target_commit, commit], text=True, cwd=root,
    ).strip()
    commits = subprocess.check_output(["git", "rev-list", f"{base}..{commit}"], text=True, cwd=root)
    reasons = []
    for sha in commits.splitlines():
        path = result_path(sha)
        if path.is_file():
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("status") == "no_update":
                reasons.append(f"- `{sha[:12]}` {record['reason']}")

    if reasons:
        body = body.rstrip() + "\n\n## 정본 갱신이 불필요했던 이유\n\n" + "\n".join(reasons)
    if gh_api(work_ref)["object"]["sha"] != commit:
        raise ValueError("원격 작업 브랜치가 지정한 커밋을 가리키지 않습니다.")
    pr = gh_api(f"{endpoint}/pulls", "--input", "-", payload={
        "head": branch, "base": target, "title": title, "body": body, "draft": False,
    })
    return pr["html_url"]


def check_pr(
    repository: str, branch: str, target: str, *,
    commit: str | None = None, title: str | None = None, body: str | None = None,
) -> int:
    if title is not None or body is not None:
        if commit is None or not (title and title.strip() and body and body.strip()):
            print("[PR] 초안을 제출하려면 커밋 SHA와 비어 있지 않은 제목·본문이 모두 필요합니다.", file=sys.stderr)
            return 1
    owner = repository.split("/", 1)[0]
    try:
        pulls = gh_api(
            f"repos/{repository}/pulls", "-f", "state=open",
            "-f", f"head={owner}:{branch}", "-F", "per_page=2",
        )
        if not isinstance(pulls, list):
            raise ValueError("expected a list")
        matches = [
            (pr["base"]["ref"], pr["html_url"])
            for pr in pulls
            if pr["head"]["repo"]["full_name"].casefold() == repository.casefold()
            and pr["head"]["ref"] == branch
        ]
        if any(not isinstance(base, str) or not isinstance(url, str) for base, url in matches):
            raise ValueError("expected PR target and URL")
    except subprocess.CalledProcessError as error:
        print(f"[PR] 조회 실패 ({branch}): {(error.stderr or '').strip() or error.returncode}", file=sys.stderr)
        return 1
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"[PR] 조회 결과를 확인할 수 없습니다 ({branch}): {error}", file=sys.stderr)
        return 1

    if len(matches) != len(pulls) or len(matches) > 1:
        print(f"[PR] 열린 PR을 하나로 확정할 수 없습니다 ({branch}).", file=sys.stderr)
        return 1
    if not matches:
        if commit is None:
            print(f"[PR] 열린 PR이 없습니다 ({branch}).")
            return 0
        if title is None or body is None:
            command = shlex.join([
                sys.executable, str(Path(__file__).resolve()), f"--repo={repository}",
                f"--branch={branch}", f"--target={target}", f"--commit={commit}",
                "--title=PR 제목", "--body-file=pr-body.md",
            ])
            print(f"[PR] DRAFT_REQUIRED repo={repository} branch={branch} target={target} commit={commit}")
            print("메인 Gemini 세션에서 지정된 커밋을 기준으로 제목과 본문을 작성한 뒤 제출하세요.")
            print(command)
            return DRAFT_REQUIRED
        try:
            url = create_pr(repository, branch, target, commit, title=title, body=body)
        except subprocess.CalledProcessError as error:
            print(f"[PR] 생성 실패 ({branch}): {(error.stderr or '').strip() or error}", file=sys.stderr)
            return 1
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"[PR] 생성 실패 ({branch}): {error}", file=sys.stderr)
            return 1
        print(f"[PR] 신규 PR: {url}")
        print(REVIEW_NEXT_STEP)
        return 0

    base, url = matches[0]
    if base != target:
        print(f"[PR] 대상 불일치 ({branch}): 검증 대상 '{target}', 기존 PR 대상 '{base}'. {url}", file=sys.stderr)
        return 1

    print(f"[PR] 기존 PR: {url}")
    print(REVIEW_NEXT_STEP)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="GitHub repository as OWNER/REPO")
    parser.add_argument("--branch", required=True, help="Pushed branch in that repository")
    parser.add_argument("--target", required=True, help="Target branch used by pre-push")
    parser.add_argument("--commit", help="Verified pushed commit SHA. Omit to only check for an open PR.")
    parser.add_argument("--title", help="PR title written by the main agent.")
    parser.add_argument("--body-file", help="UTF-8 PR body file, or - to read from stdin.")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", args.repo) or args.repo.endswith(("/.", "/..")):
        parser.error("--repo must be OWNER/REPO")
    if args.commit is not None and not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.commit):
        parser.error("--commit must be a full commit SHA")
    try:
        body = None
        if args.body_file is not None:
            body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"[PR] 초안 본문을 읽을 수 없습니다: {error}", file=sys.stderr)
        return 1
    return check_pr(args.repo, args.branch, args.target, commit=args.commit, title=args.title, body=body)


if __name__ == "__main__":
    sys.exit(main())
