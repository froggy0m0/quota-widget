"""Pre-push entry point and validation result handling."""

import os
import re
import subprocess
import sys
from collections.abc import Callable

import cli_chatgpt
import cli_gemini
from canonical_review import COMMON_CRITERIA, GLOSSARY_PATH, VALIDATION_CRITERIA, is_tool_path, review_problem
from push_range import PushRangeError, comparison_start

ADVICE_HEADING_RE = re.compile(
    r"^\s*(?:(?:#{1,6}\s+|(?:[-*]|\d+[.)])\s+)(?:\*\*)?참고 조언(?:\*\*)?(?:\s*:\s*(?:\*\*)?\s*(.*)|\s*)$"
    r"|(?:\*\*)?참고 조언(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.*))$"
)
EMPTY_ADVICE_RE = re.compile(r"^(?:없음|해당\s*없음|n/a|none)\.?$", re.IGNORECASE)
LIST_PREFIX_RE = re.compile(r"^(?:[-*]|\d+[.)])\s+")


def _is_meaningful_advice_text(raw: str) -> bool:
    cleaned = LIST_PREFIX_RE.sub("", raw.strip()).strip("*").strip()
    return bool(cleaned) and not EMPTY_ADVICE_RE.fullmatch(cleaned)


def _has_actionable_advice(explanation: str) -> bool:
    """Return True only when at least one 참고 조언 section has non-empty advice."""
    lines = explanation.splitlines()
    for idx, line in enumerate(lines):
        match = ADVICE_HEADING_RE.match(line)
        if not match:
            continue
        inline = next((group for group in match.groups() if group is not None), "")
        if inline.strip():
            if _is_meaningful_advice_text(inline):
                return True
            continue
        collected: list[str] = []
        for follow in lines[idx + 1 :]:
            stripped = follow.strip()
            if not stripped:
                if collected:
                    break
                continue
            if stripped.startswith("#") or ADVICE_HEADING_RE.match(follow):
                break
            collected.append(stripped)
        if any(_is_meaningful_advice_text(item) for item in collected):
            return True
    return False


def validate_change(base_sha: str, local_sha: str) -> str:
    reviewer = os.environ.get("CANVAS_TRACE_PRE_PUSH_REVIEWER")
    if reviewer is None:
        config = subprocess.run(
            ["git", "config", "--local", "--get", "canvasTrace.prePushReviewer"],
            capture_output=True, text=True,
        )
        if config.returncode not in (0, 1):
            config.check_returncode()
        reviewer = "codex" if config.returncode == 1 else config.stdout.rstrip("\n")
    backends = {"codex": cli_chatgpt.run_prompt, "gemini": cli_gemini.run_prompt}
    if reviewer not in backends:
        raise ValueError(f"알 수 없는 pre-push 검증자 {reviewer!r}. codex 또는 gemini를 지정하세요.")

    prompt = f"""외부 스킬 문서를 열거나 서브에이전트에 위임하지 말고 직접 검토해.
코드·캔버스·정본의 일치 여부를 읽기 전용으로 검증해.
비교 시작점 A: {base_sha}
이번 push 대상 커밋 C: {local_sha}

A와 C에 저장된 상태의 차이를 확인하고, 기준 추적에는 A의 기존 정본·선행 캔버스(`git show A:...`)와 A→C의 캔버스 결정을, 현재 구현·정본 대조에는 C의 파일을 읽어.
용어집({GLOSSARY_PATH}, 존재 시)도 A와 C의 커밋 스냅샷에서 대조하고 그 결과를 관련 항목에 포함해.
커밋 스냅샷(`git diff`/`git show`)의 정적 읽기 대조만 수행하고, 코드 실행이나 임의 퍼징·반복 실험은 하지 마.
작업 디렉터리의 미커밋 내용이나 현재 브랜치의 최신 상태는 검증에 사용하지 마.
{COMMON_CRITERIA}
{VALIDATION_CRITERIA}

다음 세 항목을 순서대로 끝까지 점검하고 각각 충족 / 위반 / 해당 없음 / 근거 부족 중 하나로 보고해.
1. 캔버스 요구사항과 명세
2. 정책적 예외·종료 조건·적용 범위
3. 현행 정본의 누락·충돌과 근거
파일을 수정하거나 커밋하지 마.

답변 첫 줄은 PASS, MISMATCH, INCONCLUSIVE 중 하나만 정확히 출력해.
항목별로 먼저 판정하고, 최종 첫 줄은 심각도 순위(MISMATCH > INCONCLUSIVE > PASS)에 따라 가장 높은 판정 1개를 출력해.
MISMATCH는 확정된 유효 기준(A의 정본·선행 캔버스 + A→C 캔버스 결정)에 대해 코드 위반, 캔버스 명세 누락·불일치, 근거 없는 정본 정책 추가·변경·삭제, A→C에서 추가·의미 변경한 정본 명세의 캔버스 REASONS 근거 링크 누락·오연결, 또는 유지되는 정본 명세의 기존 유효 근거 링크 무단 삭제가 확인될 때 사용해.
단순 표현 교정·기존 정본에만 근거한 유지 항목에는 신규 근거 링크를 요구하지 않아. 기존 유효 근거 링크 무단 삭제는 이 예외와 관계없이 MISMATCH야.
용어집 관련 MISMATCH는 위 용어집 검증 기준과 예외를 적용해 판단해.
첫 위반에서 멈추지 말고 세 항목을 모두 확인해 모든 위반과 보류를 한 번에 보고해. 각 위반에 기준 출처·도달 조건·위반 위치(코드 또는 문서)·대조 결과를 적어.
확정된 위반은 없지만 필수 적용 기준을 확정하거나 검증할 근거가 부족하면(대체 관계 불명확 충돌, 캔버스 없는 코드 정책 변경, 근거 읽기 불가) INCONCLUSIVE야. 막연한 가능성이나 범위 밖 가설은 근거 부족으로 세지 마.
용어집과 캔버스·정본의 정의가 충돌해 유효 기준을 확정할 수 없는 경우에도 INCONCLUSIVE야.
구현 세부 사항·플랫폼 기본 동작 등 비차단 대상에 확인할 전제나 안내 사항이 있어도 이를 차단 사유로 삼지 말고 필요한 경우에만 차단 사유와 구분된 간결한 참고 조언으로 남겨. 실제 유효 기준 위반, 캔버스 없는 신규 외부 정책 변경, 필수 적용 기준의 확정·검증 근거 부족은 참고 조언으로 완화하지 마.
확정된 위반과 보류가 모두 없으면 PASS야. 문서에 명시적 요구가 없는 비표준 실행 환경이나 극단적 경계 가정은 차단 근거로 삼지 마. 이런 관찰과 범위 확장 제안·비충돌 구현 세부 사항 과잉 수록·근거 링크의 사소한 표기 차이·정본 표현 보강은 PASS 설명의 '참고 조언:' 아래에 적어.
위 용어집 예외에 해당하는 표현이나 유효 기준과 충돌하지 않는 단독 용어집 추가·정리는 다른 위반이나 보류가 없다면 PASS야.
둘째 줄부터 세 항목의 결과와 필요한 설명을 적어.
판정 앞에는 인사말, 서식, 코드 블록을 붙이지 마.
"""
    return backends[reviewer](prompt, timeout=128)


def check_validation(
    run_validation: Callable[[str, str], str], base_sha: str, local_sha: str
) -> int:
    try:
        output = run_validation(base_sha, local_sha)
    except subprocess.TimeoutExpired:
        print("[pre-push] 내용 검증 시간 초과", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"[pre-push] {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"[pre-push] 검증 CLI 실행 실패: {error}", file=sys.stderr)
        return 1

    verdict, _, explanation = output.partition("\n")
    if verdict == "PASS":
        if _has_actionable_advice(explanation):
            print("[pre-push] PASS (참고 조언 포함 — 최종 보고 하단에 첨부 필요)", file=sys.stderr)
        if explanation.strip():
            print(explanation, file=sys.stderr, end="" if explanation.endswith("\n") else "\n")
        return 0
    if verdict == "MISMATCH":
        print("[pre-push] 내용 불일치", file=sys.stderr)
    elif verdict == "INCONCLUSIVE":
        print("[pre-push] 판단 불가", file=sys.stderr)
    else:
        print("[pre-push] 판정 형식 오류", file=sys.stderr)
        return 1
    if explanation:
        print(explanation, file=sys.stderr, end="" if explanation.endswith("\n") else "\n")
    return 1


def _is_tool_only_diff(base_sha: str, local_sha: str) -> bool:
    paths = [
        path
        for path in subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", "-z", base_sha, local_sha]
        ).decode(errors="surrogateescape").split("\0")
        if path
    ]
    return bool(paths) and all(is_tool_path(path) for path in paths)


def main(run_validation: Callable[[str, str], str] = validate_change) -> int:
    target_tips: dict[str, str] = {}
    for update in sys.stdin:
        local_ref, local_sha, remote_ref, remote_sha = update.split()
        print(
            f"[pre-push] {local_ref} {local_sha} -> {remote_ref} {remote_sha}",
            file=sys.stderr,
        )
        if local_sha.strip("0"):
            try:
                base_sha = comparison_start(local_ref, local_sha, sys.argv[2], target_tips)
            except PushRangeError as error:
                print(f"[pre-push] {error}", file=sys.stderr)
                return 1
            try:
                problem = review_problem(base_sha, local_sha, remote_sha)
            except (OSError, subprocess.CalledProcessError) as error:
                print(f"[pre-push] 정본 검토 대상을 확인하지 못했습니다: {error}", file=sys.stderr)
                return 1
            if problem:
                print(f"[pre-push] {problem}", file=sys.stderr)
                return 1
            try:
                tool_only = _is_tool_only_diff(base_sha, local_sha)
            except (OSError, subprocess.CalledProcessError) as error:
                print(f"[pre-push] 변경 파일 목록을 확인하지 못했습니다: {error}", file=sys.stderr)
                return 1
            if tool_only:
                print(
                    "[pre-push] canvas-trace 도구 파일 변경만 포함되어 내용 검증을 생략합니다.",
                    file=sys.stderr,
                )
                continue
            if check_validation(run_validation, base_sha, local_sha):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
