"""Store and check the canonical review result for a source commit."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from review_lock import open_review_lock, wait_for_review

TOOL_PATH = "canvas-trace/"
KNOWLEDGE_PATH = "canvas-trace/knowledge/"
CANVAS_PATH = "canvas-trace/knowledge/canvases/"
CANONICAL_PATH = "canvas-trace/knowledge/canonical/"
INDEX_PATH = "canvas-trace/knowledge/index.md"

COMMON_CRITERIA = (
    "대상 범위의 캔버스 요구사항과 유효한 정본을 근거로 삼아. "
    "코드 관찰만으로 정책을 확정하지 말고, 명세와 구현 세부 사항을 구분해 판단해. "
    "canvas-trace/knowledge/ 밖의 canvas-trace/ 도구 파일 변경은 대상 프로젝트의 정본·명세 검토 대상에서 제외해."
)

AUTHORING_CRITERIA = (
    "정본에는 다른 구현으로 대체해도 동일한 명세(적용 범위·입출력·표시 규칙·공개 API·불변식·정책적 예외·종료 조건)가 유지되는 내용만 남기고, "
    "내부 함수·클래스·변수명이나 최종 출력에 영향 없는 중간 계산 방식, 라이브러리 호출 인자, 내부 예외 타입 같은 구현 세부 사항은 적지 마. "
    "핵심 결론·규칙을 먼저 쓰고, 주제별 소제목과 짧은 문단·목록(조건·예외가 여럿이면 한 줄 도입 아래 '**라벨:** 설명' 하위 목록), 하위 목록을 포함한 최상위 항목 묶음·문단 사이 빈 줄로 깔끔하게 정리하고 "
    "'(명시된 기준)', '(코드에서 관찰한 동작)' 같은 기계적 꼬리표를 달지 마. "
    "코드는 캔버스 결정 반영 확인용 참고 자료로만 읽고 코드에만 있는 새 정책을 정본에 승격하지 마. "
    "코드에만 새 변경이 있고 캔버스·정본에 반영할 승인 명세가 없으면 정본에 승격하지 말고 NO_UPDATE로 기록해 pre-push에 맡겨. "
    "코드↔캔버스 불일치가 있어도 정본 초안에는 캔버스에 승인된 명세를 반영하고, 코드 불일치 차단은 pre-push에 맡겨. "
    "INCONCLUSIVE는 문서 근거 자체의 모순(캔버스 내부 모순·캔버스와 기존 정본의 대체 관계 불명확)이나 근거를 읽을 수 없을 때만 사용해."
)

VALIDATION_CRITERIA = (
    "유효 기준은 비교 시작점 A의 기존 유효 정본·선행 캔버스(이번 변경으로 대체되지 않은 항목)와 A에서 C까지의 캔버스 결정 및 명시적 대체 관계로 추적해. "
    "C에 잘못 들어간 무근거 정본이 자기 스스로의 근거가 되지 않게 주의해. "
    "항목별 유효 기준을 확정할 수 없으면(대체 관계 불명확 충돌, 캔버스 없는 코드 정책 변경, 근거 읽기 불가) MISMATCH로 단정하지 말고 INCONCLUSIVE로 둬. "
    "확정된 유효 기준을 코드가 위반하거나, 캔버스 명세가 정본에 누락·불일치하거나, 정본이 근거 없이 정책을 추가·변경·삭제한 경우에만 MISMATCH로 차단해. "
    "(명시적으로 대체된 과거 기준은 제외.) "
    "구현 세부 사항이 정본에서 생략된 것은 누락·불일치로 보지 않고 PASS야. "
    "실제 코드와 모순되지 않는 구현 세부 사항 과잉 수록도 차단하지 말고 PASS 설명의 '참고 조언:' 아래에 교정 권고로 적어."
)


def repository_root() -> Path:
    return Path(subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"], text=True,
    ).rstrip("\n"))


def is_tool_path(path: str) -> bool:
    return (
        path.startswith(TOOL_PATH)
        and path != "canvas-trace/knowledge"
        and not path.startswith(KNOWLEDGE_PATH)
    )


def needs_review(commit_sha: str) -> bool:
    paths = subprocess.check_output(
        [
            "git", "diff-tree", "--root", "-m", "--no-commit-id",
            "--no-renames", "--name-only", "-r", "-z", commit_sha,
        ]
    ).decode(errors="surrogateescape").split("\0")
    return any(
        path
        and not is_tool_path(path)
        and not path.startswith(CANONICAL_PATH)
        and (path.startswith(CANVAS_PATH) or not path.lower().endswith(".md"))
        for path in paths
    )


def result_path(commit_sha: str) -> Path:
    path = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-path", f"canvas-trace/canonical-update/{commit_sha}.json"],
        text=True,
    ).strip()
    return Path(path)


def save_result(
    commit_sha: str, status: str, reason: str, *, canonical_sha: str | None = None
) -> None:
    path = result_path(commit_sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary_path = Path(file.name)
        try:
            result = {"status": status, "reason": reason}
            if canonical_sha is not None:
                result["canonical_sha"] = canonical_sha
            json.dump(result, file, ensure_ascii=False)
            file.close()
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def _current_head_sha() -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _retry_guidance(commit_sha: str, local_sha: str, head_sha: str | None) -> tuple[str, str]:
    retry_command = f"python3 canvas-trace/hooks/post_commit.py --retry {commit_sha}"
    if head_sha is None:
        return (
            f"현재 HEAD를 확인할 수 없어 바로 재시도할 수 없습니다. "
            f"작업 브랜치에서 {commit_sha}를 현재 HEAD로 만든 뒤 {retry_command}를 실행하고 다시 push하세요.",
            f"일시적 읽기 불가나 오판이면 작업 브랜치에서 {commit_sha}를 현재 HEAD로 만든 뒤 "
            f"{retry_command}를 실행하고 다시 push하세요.",
        )
    if head_sha == commit_sha:
        if commit_sha == local_sha:
            return (
                f"원인을 확인한 뒤 {retry_command}를 실행하고 다시 push하세요.",
                f"일시적 읽기 불가나 오판이면 {retry_command}를 실행한 뒤 다시 push하세요.",
            )
        return (
            f"현재 HEAD에서 {retry_command}를 실행해 복구한 뒤, "
            "복구 후 HEAD를 기준으로(정본 커밋이 생성됐다면 그 위에) 후속 소스 커밋을 다시 적용·검증하고 작업 브랜치를 갱신해 push하세요.",
            f"일시적 읽기 불가나 오판이면 현재 HEAD에서 {retry_command}를 실행해 복구한 뒤, "
            "복구 후 HEAD를 기준으로(정본 커밋이 생성됐다면 그 위에) 후속 소스 커밋을 다시 적용·검증하고 작업 브랜치를 갱신해 push하세요.",
        )
    if commit_sha != local_sha:
        return (
            f"후속 커밋이 쌓여 바로 재시도할 수 없습니다. "
            f"후속 작업과 커밋을 보존한 뒤 작업 브랜치에서 {commit_sha}를 현재 HEAD로 만들어 {retry_command}를 실행하고, "
            "복구 후 HEAD를 기준으로(정본 커밋이 생성됐다면 그 위에) 후속 소스 커밋을 다시 적용·검증한 뒤 push하세요.",
            f"일시적 읽기 불가나 오판이면 후속 작업과 커밋을 보존한 뒤 작업 브랜치에서 {commit_sha}를 현재 HEAD로 만들어 "
            f"{retry_command}를 실행하고, 복구 후 HEAD를 기준으로(정본 커밋이 생성됐다면 그 위에) 후속 소스 커밋을 다시 적용·검증한 뒤 push하세요.",
        )
    return (
        f"현재 HEAD({head_sha})가 {commit_sha}가 아니므로 작업 브랜치를 체크아웃해 {commit_sha}를 현재 HEAD로 만든 뒤 "
        f"{retry_command}를 실행하고 다시 push하세요.",
        f"일시적 읽기 불가나 오판이면 작업 브랜치를 체크아웃해 {commit_sha}를 현재 HEAD로 만든 뒤 "
        f"{retry_command}를 실행하고 다시 push하세요.",
    )


def review_problem(base_sha: str, local_sha: str, remote_sha: str) -> str | None:
    args = ["git", "rev-list", local_sha, f"^{base_sha}"]
    if remote_sha.strip("0"):
        args.append(f"^{remote_sha}")
    commits = subprocess.check_output(args, text=True).splitlines()
    for commit_sha in commits:
        if not needs_review(commit_sha):
            continue
        path = result_path(commit_sha)
        with open_review_lock(path) as lock:
            if not wait_for_review(lock, commit_sha):
                return (
                    f"{commit_sha}: 정본 갱신 대기 시간이 지났습니다. "
                    "갱신이 끝난 뒤 git push를 다시 실행하세요."
                )
            try:
                result = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
                return f"{commit_sha}: 정본 검토 결과를 확인할 수 없습니다. {retry_instruction}"
        if not isinstance(result, dict):
            retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
            return f"{commit_sha}: 정본 검토 결과 형식이 잘못되었습니다. {retry_instruction}"
        status, reason = result.get("status"), result.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
            return f"{commit_sha}: 정본 검토 이유가 기록되지 않았습니다. {retry_instruction}"
        if status == "update_required":
            return f"{commit_sha}: 정본 갱신이 아직 필요합니다. {reason}"
        if status == "inconclusive":
            _, inconclusive_retry_instruction = _retry_guidance(commit_sha, local_sha, _current_head_sha())
            return (
                f"{commit_sha}: 정본 검토 판단이 보류되었습니다. {reason} "
                "문서 모순이면 해당 커밋을 수정(HEAD는 git commit --amend, 이전 커밋은 rebase 후 후속 커밋·정본 연결 재검증)하고, "
                f"{inconclusive_retry_instruction}"
            )
        if status == "failed":
            retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
            return f"{commit_sha}: 정본 검토에 실패했습니다. {reason} {retry_instruction}"
        if status == "updated":
            canonical_sha = result.get("canonical_sha")
            if not isinstance(canonical_sha, str) or len(canonical_sha) != len(commit_sha) or any(
                digit not in "0123456789abcdef" for digit in canonical_sha
            ):
                retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
                return f"{commit_sha}: 정본 커밋 SHA가 기록되지 않았습니다. {retry_instruction}"
            included = subprocess.run(
                ["git", "merge-base", "--is-ancestor", canonical_sha, local_sha],
                capture_output=True,
            )
            if included.returncode:
                return (
                    f"{commit_sha}: 정본 커밋 {canonical_sha}가 이번 push에 포함되지 않았습니다. "
                    "정본 커밋을 포함해 git push를 다시 실행하세요."
                )
            print(f"[pre-push] {commit_sha}: 정본 갱신 커밋을 확인했습니다.", file=sys.stderr)
            continue
        if status != "no_update":
            retry_instruction, _ = _retry_guidance(commit_sha, local_sha, _current_head_sha())
            return f"{commit_sha}: 정본 검토 상태를 확인할 수 없습니다. {retry_instruction}"
        print(f"[pre-push] {commit_sha}: 정본 갱신이 불필요해 내용 검증을 이어갑니다.", file=sys.stderr)
    return None
