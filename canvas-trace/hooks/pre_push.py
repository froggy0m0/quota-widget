"""Pre-push entry point and validation result handling."""

import os
import subprocess
import sys
from collections.abc import Callable

import cli_chatgpt
import cli_gemini
from canonical_review import APPLICABLE_CRITERIA, review_problem
from push_range import PushRangeError, comparison_start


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

A와 C에 저장된 상태의 차이를 확인하고, 판단에 필요한 파일은 C에서 읽어.
커밋 스냅샷(`git diff`/`git show`)의 정적 읽기 대조만 수행하고, 코드 실행이나 임의 퍼징·반복 실험은 하지 마.
작업 디렉터리의 미커밋 내용이나 현재 브랜치의 최신 상태는 검증에 사용하지 마.
{APPLICABLE_CRITERIA}

다음 세 항목을 순서대로 끝까지 점검하고 각각 충족 / 위반 / 해당 없음 / 근거 부족 중 하나로 보고해.
1. 캔버스 요구사항과 입출력 계약
2. 예외·종료 조건·적용 범위
3. 현행 정본의 누락·충돌과 근거
파일을 수정하거나 커밋하지 마.

답변 첫 줄은 PASS, MISMATCH, INCONCLUSIVE 중 하나만 정확히 출력해.
MISMATCH는 현재 변경에서 코드·캔버스·정본이 명백히 충돌하거나, 일반적인 실행 환경과 정상 입력 범위에서 명시된 계약 위반이 확인될 때만 사용해.
첫 위반에서 멈추지 말고 세 항목을 모두 확인해 모든 위반을 한 번에 보고해. 각 위반에 기준 출처·도달 조건·코드 위치·관찰 결과를 적어.
확인한 위반은 없지만 적용 기준을 검증할 증거가 부족하면 INCONCLUSIVE야. 범위 밖 가설은 근거 부족으로 세지 마.
적용되는 기준이 충족되면 PASS야. 문서에 명시적 요구가 없는 비표준 실행 환경이나 극단적 경계 가정은 차단 근거로 삼지 마. 이런 관찰과 범위 확장 제안·정본 표현 보강은 PASS 설명의 '참고 조언:' 아래에 적어.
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
            if check_validation(run_validation, base_sha, local_sha):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
