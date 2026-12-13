# 에이전트 작업 흐름 실행 지침

작업을 시작할 때 정본을 확인하고 캔버스를 작성한 뒤 커밋·푸시하며, 로컬 `pre-push` 검증을 통과하면 PR을 열고 메인 에이전트가 교차검토 결과를 GitHub Check Run(`main` 대상은 `canvas-trace/cross-review-main`, 그 외 대상은 `canvas-trace/cross-review`)으로 기록해 사람의 최종 `squash` 병합을 준비한다.

## 작업 시작과 로컬 커밋·푸시

### 1. 정본 확인

* 작업을 시작하기 전에 `canvas-trace/knowledge/index.md`를 열어 현재 프로젝트에 적용 중인 정본 문서를 확인한다.
* `index.md`에 등록된 정본이 아직 없다면 정본이 없는 초기 상태임을 확인하고 작업을 진행한다.

### 2. 작업 캔버스 작성 (`pre-commit` 필수 규격)

코드·테스트·실행 설정 등을 변경해 커밋할 때는 같은 커밋에 유효한 작업 캔버스를 함께 스테이징한다.

* **저장 경로 및 파일명:** `canvas-trace/knowledge/canvases/YYYY-MM-DD_작업명.md` (예: `canvas-trace/knowledge/canvases/2026-12-10_로그인-검증.md`)
* **YAML frontmatter 필수 필드:** `type: Work Canvas`, 비어 있지 않은 `title`, `description` (`tags`, `sources`는 선택)
* **필수 본문 섹션:** `## 작업 배경과 해결할 문제`, `## 요구사항과 작업 범위`, `## REASONS`
* **`## REASONS` 작성 규칙:** `1.`처럼 번호가 붙은 결정 주제를 하나 이상 적고, 각 주제 아래 들여쓴 `- **처음 결정** — ...`과 `- **이유** — ...`를 채운다. 구현 중 결정이 바뀌면 같은 주제 아래 `- **변경 1** — ...`과 `- **이유** — ...`를 순서대로 덧붙인다.
* **캔버스 생략 예외 및 현재 제한:** 정본 문서(`canvas-trace/knowledge/canonical/*.md`), 정본 인덱스(`canvas-trace/knowledge/index.md`), 실행 환경이나 동작에 영향을 주지 않는 명확한 일반 Markdown 링크 문구 수정 등은 캔버스를 생략할 수 있다. 판단이 불확실하거나 `.ipynb` 노트북을 수정하는 경우, 현재 `pre-commit` 훅은 보수적으로 작업 캔버스를 요구한다.

아래 템플릿을 복사해 내용만 채우면 `pre-commit` 규격 검사를 통과한다.

```markdown
---
type: Work Canvas
title: 작업 제목
description: 이번 작업의 목적과 변경 범위를 한 줄로 요약한다.
tags: [주제]
---

## 작업 배경과 해결할 문제

이번 작업이 필요한 배경과 해결하려는 문제를 적는다.

## 요구사항과 작업 범위

- 이번 작업에서 구현하거나 변경하는 범위와 이유를 적는다.

## REASONS

1. **주요 설계 또는 구현 결정**
   - **처음 결정** — 선택한 구현 방식이나 기준을 적는다.
   - **이유** — 해당 방식을 선택한 근거를 적는다.
```

### 3. 커밋·병합 후 정본 갱신 및 복구

* **자동 정본 검토:** 코드·캔버스를 커밋하면 `post-commit` 훅이 Gemini CLI(`agy --print`)로 정본 갱신 필요 여부를 검토해 `.git/canvas-trace/canonical-update/<커밋-SHA>.json`에 기록한다. 갱신이 필요하면 OKF 규격(`type: Canonical`, `title`, `description`)을 검증한 뒤 별도 정본 커밋을 생성하며, 신규 정본은 `canvas-trace/knowledge/index.md`의 `## 등록된 정본` 목록에 상대 링크를 자동 등록한다.
* **병합 최신화 자동 검토:** 뒤처진 작업 브랜치를 충돌 없이 `git merge`로 최신화해 새 병합 커밋이 만들어질 때는 `post-merge` 훅이 같은 정본 검토를 실행한다. (fast-forward 및 `--squash` 병합에서는 실행하지 않는다.)
* **타임아웃·실패 시 재시도:** 정본 검토 CLI의 실행 제한 시간(128초)을 초과하거나 오류가 발생해 `failed`가 기록되면, 원인을 해결한 뒤 아래 명령으로 해당 커밋을 재검토하고 다시 push한다.

```sh
python3 canvas-trace/hooks/post_commit.py --retry <커밋-SHA>
```

* **정본 직접 수정:** 문구가 빠졌거나 충돌하면 `canvas-trace/knowledge/canonical/*.md`를 직접 수정해 커밋할 수 있다. 푸시 전 일치 검사는 계속 적용된다. 앞선 소스 커밋에 `failed`가 기록되어 있으면 정본 수정과 별도로 해당 SHA의 `--retry`도 필요하다.

### 4. PR 대상 브랜치 설정 및 푸시

하위 디렉터리에서도 스크립트의 절대 경로를 지정해 실행할 수 있다.

* 기본 PR 대상 브랜치는 `main`이다.
* 하위 작업 브랜치를 상위 작업 브랜치에 먼저 합치는 등 `main` 외 대상이 필요할 때만 로컬 Git 설정에 대상을 지정한다.

```sh
git config --local branch.<작업-브랜치>.canvasTracePrBase <대상-브랜치>
```

* **`pre-push` 검증자 전환(선택):** 기본 검증자는 `codex`다. Codex를 메인 세션으로 써서 푸시 전 교차검증을 Gemini(`agy --print`)로 바꾸고 싶을 때만 로컬 Git 설정 또는 환경변수를 지정한다. 적용 우선순위는 환경변수 `CANVAS_TRACE_PRE_PUSH_REVIEWER` → 로컬 Git 설정 `canvasTrace.prePushReviewer` → 기본값 `codex`다. (`codex`·`gemini` 외의 값은 검증 CLI를 호출하지 않고 푸시를 차단한다.)

```sh
git config --local canvasTrace.prePushReviewer gemini
```

---

## PR 교차검토와 병합

### 실행 절차

1. **브랜치 푸시 및 PR 확보:** `python3 canvas-trace/push_work.py --remote <원격> --branch <작업-브랜치>`를 실행한다.
   * **기존 PR이 있는 경우:** 대상 브랜치가 일치하면 기존 PR URL을 출력하고 종료한다(`0`).
   * **신규 PR이 필요한 경우 (`DRAFT_REQUIRED`, 종료 코드 `2`):** 출력된 저장소·브랜치·대상·커밋 SHA를 확인한 뒤, 메인 에이전트가 해당 커밋과 작업 캔버스를 바탕으로 PR 제목과 Markdown 본문을 작성해 `open_pr.py`에 `--title`과 `--body-file`(경로 또는 표준 입력 `-`)로 전달한다. `open_pr.py`는 원격 SHA 일치 여부와 중복 PR 여부를 다시 확인하고 `no_update` 사유를 자동 첨부해 PR을 생성한다.
   * **완료 기준:** `pre-push` 검증이 통과하고 기존 PR 또는 신규 PR URL을 확보한다. PR URL을 확보하면 바로 2단계 교차검토를 시작한다.
2. **검토 기준 버전 고정 및 대조:** PR의 현재 대상 브랜치 이름(`base_ref`), 작업 브랜치 끝 커밋(`head_sha`), 대상 브랜치 끝 커밋(`base_sha`)을 확인하고, 해당 커밋 조합의 코드·캔버스·정본과 대상 브랜치의 선행 관련 변경을 대조한다.
   ```sh
   gh api repos/<OWNER>/<REPO>/pulls/<PR번호> --jq '{base_ref: .base.ref, base_sha: .base.sha, head_sha: .head.sha}'
   ```
   * **새 컨텍스트 검토(권장):** 작업 편향을 줄이기 위해 가능하면 독립된 새 컨텍스트(서브에이전트)에서 대조를 수행한다. PR 제목·본문을 함께 전달하되 **미검증 주장으로 취급해 반드시 실제 커밋된 코드·캔버스·정본과 대조**한다.
   * **검토 항목 표기 규칙:** 각 항목 앞에 `✅` 문제 없음, `❌` 문제 확인, `⚠️` 추가 확인 필요 중 하나를 붙인다.
     * `✅`/`❌`/`⚠️` **필요한 정본 갱신 반영** — 정본 갱신이 애초에 필요 없는 작업도 `✅`로 표시한다.
     * `✅`/`❌`/`⚠️` **필요한 내용만 정본에 반영** — 캔버스·코드에 없는 과잉 반영이나 근거 불명확 항목 여부를 적는다.
     * `✅`/`❌`/`⚠️` **코드·캔버스·정본 일치** — 세 기준의 정합성과 대상 브랜치의 관련 최신 변경과 어긋나는 내용을 적는다.
   * **완료 기준:** 세 검토 항목의 통과·불일치·판단 불가 여부와 근거가 확정된다.
3. **결과 저장 및 상태 기록:** 검토 결과를 JSON 파일로 저장한 뒤 `record_review.py`로 GitHub Check Run을 기록한다. `base_ref`가 `main`인 PR에는 `canvas-trace/cross-review-main`을, 그 외 대상 브랜치 PR에는 `canvas-trace/cross-review`를 기록한다.
   * **완료 기준:** 대상 브랜치에 맞는 Check Run(`canvas-trace/cross-review-main` 또는 `canvas-trace/cross-review`) 기록 결과와 상태(성공·실패·재검토 필요)가 확인된다.
4. **검토 이력 공유 및 후속 분기:** PR 댓글 작성이 승인된 경우 첫 검토와 재검토 모두 완료한 회차마다 새 PR 댓글 1건을 작성하고 이전 댓글은 그대로 보존한다. 사전 승인이 없으면 별도 확인 없이 즉시 채팅으로 보고한다. Check Run 기록과 댓글 공유는 별도 역할이며, 최종 승인과 `squash` 병합은 사람이 수행한다.
   * PR 제목·본문의 핵심 주장이 실제 커밋과 명백히 어긋나면 `코드·캔버스·정본 일치` 항목에 `❌`를 기록하고 Check Run을 `failure`로 차단해 PR 설명을 수정한 뒤 재검토한다. 사소한 표현 보강, 비차단 엣지케이스 제안, 또는 `push_work.py` 실행 중 `PASS` 아래 출력된 `pre-push` 참고 조언은 최종 검토 보고 하단에 `참고 조언`으로 별도 덧붙인다.
   * **완료 기준 (Check Run `success` 확인 시):** 검토 결과 공유를 마치고 사람에게 최종 병합 판단을 넘긴다.
   * **완료 기준 (검토 실패·판단 불가·기록 오류 시):** 검토 또는 기록 결과와 함께 필요한 다음 조치를 공유하고 병합 단계로 넘기지 않는다.

### 검토 결과 JSON 작성

저장소 루트에서 기본 결과 디렉터리 경로를 확인한 뒤 회차별 JSON 파일을 저장한다. 일반 저장소의 기본 경로는 `.git/canvas-trace/reviews/`다.

```sh
git rev-parse --git-path canvas-trace/reviews
```

```json
{
  "repository": "owner/repo",
  "pr_number": 42,
  "base_ref": "main",
  "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "verdict": "pass",
  "evidence": {
    "필요한 정본 갱신 반영": "정본에 반영한 기준과 확인 근거",
    "필요한 내용만 정본에 반영": "정본 변경 범위와 확인 근거",
    "코드·캔버스·정본 일치": "구현과 문서의 일치 및 대상 브랜치 확인 근거"
  }
}
```

* **필수 필드:** `repository`, `pr_number`, `base_ref`, `head_sha`, `base_sha`, `verdict`, `evidence`를 포함한다.
* **근거 항목:** `evidence` 안의 세 항목(`필요한 정본 갱신 반영`, `필요한 내용만 정본에 반영`, `코드·캔버스·정본 일치`)을 모두 채운다.
* **판정값(`verdict`):** `pass`, `fail`, `inconclusive` 중 하나만 사용한다.

### GitHub 필수 검사 기록 (`record_review.py`)

```sh
python3 canvas-trace/record_review.py --result-file pr-42-review.json
```

* `--result-file`은 유일한 필수 인자다. 경로 구분자 없는 파일명만 전달하면 Git 관리 영역의 `canvas-trace/reviews/`에서 찾고, `./foo.json`이나 `sub/foo.json`은 호출 디렉터리 기준으로 읽으며 절대 경로도 사용할 수 있다.
* **대상 브랜치별 Check Run 이름 분리:** `base_ref`가 `main`이면 `canvas-trace/cross-review-main`, 그 외 브랜치면 `canvas-trace/cross-review`로 기록해 다른 대상 브랜치 PR의 통과 기록이 `main` Ruleset에 재사용되지 않도록 분리한다.
* **기록 직전 검증 및 상태 매핑:** 스크립트는 기록 직전에 PR의 현재 `base_ref`, `head_sha`, `base_sha`를 다시 조회한다.
  * 조회한 `base_ref`, `head_sha`, `base_sha` 중 하나라도 검토 당시와 다르면 성공을 기록하지 않고 변경된 기준으로 재검토를 안내하며, 해당 검토에 이전 `success` 기록이 있을 때만 `action_required`로 갱신한다.
  * 세 값이 검토 당시와 모두 일치할 때는 `verdict`에 따라 `pass`는 `success`, `fail`은 `failure`, `inconclusive`는 `action_required`로 기록한다.
* **기록 실패 복구:** 네트워크·API 오류로 기록에 실패하면 현재 판정과 실패 사실을 함께 보고한다. 대상 브랜치와 두 SHA가 그대로라면 같은 결과 파일로 명령을 재실행한다. 기존 Check Run은 식별자로 조회해 재사용하거나 갱신한다.

### PR 변경 및 대상 브랜치 선행 변경 시 재검토

검토 후 PR의 관련 내용(커밋 또는 PR 제목·본문)이 바뀌었거나, 다른 PR이 먼저 `main`에 병합되어 작업 브랜치를 최신화했을 때 재검토를 수행하고 위와 동일한 승인 기준으로 결과를 공유한다.

* **부분 재검토:** 직전 통과 기록과 당시 두 SHA를 확인할 수 있고, 최신화 전후 PR 자체의 변경 내용이 같으며, 대상 브랜치 신규 변경의 영향 범위를 판단할 수 있을 때 영향받는 항목만 재검토한다.
* **전체 재검토:** 충돌 해결로 PR 내용이 바뀌었거나 이전 근거·영향 범위를 판단하기 어려울 때 `evidence` 세 항목을 모두 다시 검토한다.
* 수행한 재검토를 통과하면 갱신된 새 `head_sha`와 새 `base_sha`를 담은 결과 파일로 `record_review.py`를 다시 실행한다.
* **동일 `main` 대상 PR 교체·재지정 시 운영 규칙:** GitHub Check Run은 커밋 SHA에 연결되므로, `main` 대상 PR을 닫고 같은 `head_sha`로 새 `main` 대상 PR을 열거나 `main → 다른 대상 → main`으로 대상 브랜치를 다시 지정하면 기존 성공 기록이 그대로 유지될 수 있다. 이 경우 새 커밋을 생성한 뒤 다시 검토하고 기록한다.
