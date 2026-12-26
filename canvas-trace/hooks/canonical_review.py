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
GLOSSARY_PATH = "canvas-trace/knowledge/glossary.md"

COMMON_CRITERIA = (
    "대상 범위의 캔버스 요구사항과 유효한 정본을 근거로 삼아. "
    "코드 관찰만으로 정책을 확정하지 말고, 명세와 구현 세부 사항을 구분해 판단해. "
    "canvas-trace/knowledge/ 밖의 canvas-trace/ 도구 파일 변경은 대상 프로젝트의 정본·명세 검토 대상에서 제외해."
)

AUTHORING_CRITERIA = (
    f"대상 커밋에 {GLOSSARY_PATH}가 있으면 읽기 전용으로 참조해 표준 용어를 유지하고 등록된 지양 표현을 피해. "
    "용어집 자체는 자동 수정안(files)에 넣지 마. "
    "아래 서술 기준은 기존 승인 정책에 따라 정본 기록 대상으로 확정된 명세에만 적용해. "
    "정본에는 사용자·모듈 소비자가 의존하며 다른 구현으로 대체해도 유지되는 명세(적용 범위·입출력·표시 규칙·공개 API·불변식·정책적 예외·상태 전환 및 복구 결과·종료 조건)만 남기고, "
    "외부 동작·불변식을 유지한 채 내부 구현을 교체할 때 바뀔 수 있는 구현 세부 사항은 모두 생략해. "
    "생략 대상은 예시 항목에 한정되지 않으며, 내부 함수·클래스·변수명과 호출 순서, 최종 출력에 영향 없는 중간 계산 방식, 라이브러리 호출 인자, 내부 예외 타입, "
    "명세에 포함되지 않는 내부 계산식·보정 상수·내부 우선순위, 임시 저장소·중간 상태 관리, 이벤트·리스너·콜백 처리 방식 등이 대표적인 구현 세부 사항이야. "
    "종료·취소·닫기·오류 등 상태 전환 시 복구해야 할 대상 상태와 보장 조건은 승인된 명세 범위 안에서 구체적으로 설명하고, 복구를 구현하는 내부 메커니즘은 적지 마. "
    "수치는 승인된 명세에 속해 사용자·소비자가 의존하는 기준(예: 공개 설정값·기본값·제한값·임계치·표시 정밀도 등)을 유지하고, 명세에 포함되지 않는 구현 목적의 계산·정렬·보정 수치는 생략해. "
    "코드에만 존재하고 캔버스·기존 정본에서 승인되지 않은 공개 수치·복구 대상·예외 동작 등은 구체적 설명이나 수치 유지를 이유로 추가하지 말고 기존 승인·NO_UPDATE 규칙에 따라 처리해. "
    "핵심 결론·규칙을 먼저 쓰고, 주제별 소제목과 짧은 문단·목록, 하위 목록을 포함한 최상위 항목 묶음·문단 사이 빈 줄로 깔끔하게 정리해. "
    "독립적으로 확인·적용하는 규칙을 접속사나 긴 괄호로 이어 붙이지 마. "
    "각각 단일 규칙이나 짧은 설명으로 끝나는 항목이 여럿이면 한 줄 도입 아래 '**라벨:** 설명' 하위 목록으로 쓰고, 독립 규칙이 하나인 항목은 추가로 나누지 마. "
    "한 라벨 아래 독립 규칙이 둘 이상이면 '**라벨**' 아래 하위 불릿으로 분리해. "
    "목록은 기본 2단을 권장하며, 3단 이상으로 깊어지면 여러 라벨을 묶는 상위 주제 불릿을 현재 상위 제목보다 한 단계 낮은 소제목으로 승격하는 방안을 우선 검토해. "
    "필수 템플릿·번호 절차와 앞뒤 항목의 논리적 소속을 우선 보존해. "
    "조건–결과 대응이나 다중 조건·속성 비교에는 표를 우선하고, 단순 나열에는 목록을 유지해. "
    "진입 경로(명령, 단축키, API, 훅, 모드 등)가 2개 이상이고 적용 조건·동작·결과가 서로 대응하면 Markdown 표(예: 진입 경로 | 적용 조건 | 동작 | 결과/복구)를 우선 사용해. "
    "셀에는 관찰 가능한 조건과 결과를 간결하게 적고, 단일 경로이거나 대응 구조가 없는 규칙에는 불릿 목록을 사용해. "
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
    "확정된 유효 기준을 코드가 위반하거나, 캔버스 명세가 정본에 누락·불일치하거나, 정본이 근거 없이 정책을 추가·변경·삭제하거나, "
    "A→C에서 추가하거나 의미를 변경한 정본 명세에 해당 결정을 뒷받침하는 캔버스 REASONS 근거 링크가 누락·오연결(기존 링크만 남고 새 결정 링크가 빠진 경우, 없는 경로·번호 참조 포함)되었거나 유지되는 정본 명세에서 기존 유효 근거 링크를 근거 없이 삭제한 경우 MISMATCH로 차단해. "
    "명시적으로 대체된 과거 기준은 제외해. 링크가 원래 없던 기존 유지 항목의 단순 표현 교정, 기존 정본에만 근거한 유지 항목, 명세 삭제에는 신규 근거 링크를 요구하지 않아. "
    "같은 캔버스 REASONS의 연속 항목은 블록 아래 하나의 근거 줄을 공유할 수 있어. "
    "구현 세부 사항이 정본에서 생략된 것은 누락·불일치로 보지 않아. "
    "기존 유효 기준에 어긋나지 않고 새로운 외부 정책에도 해당하지 않는 구현 세부 사항과 플랫폼·런타임·프레임워크의 기본 동작은 차단 사유(MISMATCH·INCONCLUSIVE)로 삼지 마. "
    "대표적인 비차단 유형은 유효 기준이 요구하는 외부 동작·불변식을 유지하는 구현 세부 사항(예: 중복 작업 생략·캐싱 등의 내부 최적화)과 "
    "유효 기준이 별도로 재정의하지 않은 플랫폼·런타임·프레임워크의 기본 동작(저장·표시·입출력 등)을 따르거나 위임하는 경우야. "
    "유효 기준 위반의 구체적 정황이 없는 내부 최적화에 대해 등가성을 완전히 증명할 수 없다는 이유만으로 INCONCLUSIVE 사유로 삼지 마. "
    "실제 유효 기준 위반은 기존대로 MISMATCH 사유로, 캔버스 없는 신규 외부 정책 변경이나 필수 적용 기준을 확정·검증할 근거가 부족한 경우는 기존대로 INCONCLUSIVE 사유로 판단해. "
    "실제 코드와 모순되지 않는 구현 세부 사항 과잉 수록과 캔버스·REASONS 번호로 추적 가능한 근거 링크의 사소한 표기 차이(주제명 축약 등)는 차단하지 말고 필요한 경우 교정 권고로 안내해. "
    f"A 시점의 기존 용어집({GLOSSARY_PATH}, 존재 시)과 A→C의 용어집 변경도 함께 대조해. "
    "용어집의 서로 다른 개념을 혼동해 정책·명세·코드 정합성이 어긋났거나, "
    "A→C에서 새로 작성·수정한 기준 문구(정본의 제목·정의·규범 문장, 캔버스의 요구사항·결정)에 "
    "승인된 대체 없이 용어집에 등록된 지양 표현을 사용했으면 MISMATCH로 차단해. "
    "캔버스 REASONS에 명시적으로 승인된 용어 등록·이름 변경·정의 변경·폐기가 용어집에 누락됐거나 "
    "용어집 변경이 유효 정본·캔버스 기준과 충돌하는 경우도 MISMATCH야. "
    "용어집과 캔버스·정본의 정의가 충돌해 유효 기준을 확정할 수 없으면 INCONCLUSIVE로 둬. "
    "용어집의 지양 표현 설명 칸, 인용, 변경되지 않은 과거 캔버스(역사적 기록), 기존 코드·API 식별자, "
    "주변 일반 설명 문구, 용어집에 미등록된 사소한 표현 흔들림은 지양 표현 차단 대상에서 제외해. "
    "기존 유효 정본·캔버스와 충돌하지 않는 단독 용어집 추가·정리를 허용해. "
    "이런 비차단 사례는 다른 위반이나 보류 사유가 없으면 PASS로 보고하고 필요한 경우에만 참고 조언을 남겨."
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
        and path != GLOSSARY_PATH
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
