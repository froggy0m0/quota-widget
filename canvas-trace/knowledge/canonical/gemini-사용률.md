---
type: Canonical
title: Gemini 5시간 사용률 표시
description: Antigravity CLI에서 조회한 Gemini 5시간 사용률을 위젯에 표시하는 기준과 입출력 계약, 예외·종료 조건, 적용 범위를 정의한다.
---

## 적용 범위

- **공급자 지원:** 위젯 공급자 목록(`PROVIDERS`)에 `gemini` (`Gemini`)를 포함한다. 우클릭 메뉴, 실행 인자(`--provider gemini`), 진단 모드(`--probe --provider gemini`)에서 Gemini를 선택·점검할 수 있다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) 요구사항과 작업 범위)
- **실행 환경 조건 (명시된 기준):** Windows에서 Antigravity CLI 1.5.22 이상이 설치되어 `PATH`에서 `agy`를 실행할 수 있어야 하며, Google 계정에 로그인된 상태여야 한다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) 요구사항과 작업 범위·Windows EXE 검증 기준, `README.md`)

## 입출력 계약

### 1. 데이터 출처 및 입력 스키마

- **조회 명령 (명시된 기준):** `agy usage --json`을 실행해 `gemini-5h`의 `remaining_fraction`을 읽는다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) REASONS 1. Gemini 사용량 데이터 출처)
- **JSON 파싱 계약 (코드에서 관찰한 동작):** `src/gemini_quota.py`의 `get_five_hour_usage`는 아래 조건을 모두 만족하는 첫 번째 버킷만 유효한 입력으로 처리한다.
  - 최상위 `document["status"] == "SUCCESS"` 및 `document["command"]["name"] == "usage"`
  - `document["command"]["data"]["groups"]` 내 각 `group["buckets"]`에서 `bucket["id"] == "gemini-5h"` 및 `bucket["window"] == "5h"`
  - `bucket["remaining_fraction"]`의 타입이 `int` 또는 `float`(`type(remaining) in (int, float)`)이고 `0 <= remaining <= 1`

### 2. 사용률 계산 및 출력

- **표시값 기준 (명시된 기준):** `(1 - remaining_fraction) × 100`을 계산해 위젯에 정수 퍼센트로 표시한다. 예를 들어 `remaining_fraction`이 `0.92`이면 `8%`를 표시한다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) Windows EXE 검증 기준, REASONS 1. Gemini 사용량 데이터 출처)
- **반환값 및 툴팁 (코드에서 관찰한 동작):**
  - `get_five_hour_usage`는 `round((1 - remaining) * 100, 8)`의 값을 반환한다. 잔여 비율이 정수 `0` 또는 `1`이면 각각 정수 `100` 또는 `0`을 반환하며, 실수 입력에는 실수를 반환한다.
  - 정상 조회 시 `DeerWidget._tick`은 `("usage", value)` 이벤트를 받아 `self.usage = float(value)`, `self.healthy = True`, `self.error = ""`로 갱신하며, 툴팁 기본 문구는 `"Gemini 5시간 사용률 · 1분 간격 조회"`이다.

### 3. 폴링 및 프로세스 실행 방식

- **폴링·타임아웃·콘솔 숨김 (명시된 기준):** `agy usage --json` 조회가 완료된 뒤 60초(`POLL_SECONDS = 60`)를 기다린다. 호출마다 20초 타임아웃을 적용하며 Windows에서는 `CREATE_NO_WINDOW` 플래그를 사용한다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) REASONS 2. CLI 폴링 방식과 콘솔 창 숨김)
- **서브프로세스 호출 세부 (코드에서 관찰한 동작):** `read_usage`는 `subprocess.run(["agy", "usage", "--json"], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", check=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))`로 실행한다.

## 예외와 종료 조건

### 1. 조회 실패 시 표시 초기화

- **표시 초기화 정책 (명시된 기준):** 조회에 실패하거나 `agy`를 사용할 수 없을 때는 Codex와 달리 이전 사용률을 유지하지 않고 `None`으로 비워 `—`를 표시한다. (근거: [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-사용률.md) 요구사항과 작업 범위, REASONS 3. 오류·미연결 시 `—` 초기화 정책)
- **UI 상태 전이 (코드에서 관찰한 동작):** `src/main.py`의 `DeerWidget._tick`에서 `kind != "usage"`이고 `self.provider != "codex"`이면 `self.usage = None`, `self.healthy = False`, `self.error = str(value)`로 설정하고, `_render`에서 `missing_text="—"`로 렌더링한다.

### 2. 예외 변환 및 오류 메시지

- **코드에서 관찰한 동작 (`src/gemini_quota.py`):**
  - `get_five_hour_usage`에서 필수 키 누락(`KeyError`), 타입 오류(`TypeError`), 상태·범위 불일치(`ValueError`)가 발생하거나 대상 버킷을 찾지 못하면 `ValueError("Gemini 5시간 사용률을 확인할 수 없습니다.")`를 발생시킨다.
  - `read_usage`에서 `FileNotFoundError`가 발생하면 `RuntimeError("Antigravity CLI(agy)를 찾을 수 없습니다.")`를 발생시킨다.
  - `read_usage`에서 `OSError`, `ValueError`(JSON 디코딩 실패 및 `get_five_hour_usage` 검증 실패 포함), `subprocess.SubprocessError`(종료 코드 0이 아닌 경우 및 20초 타임아웃 포함)가 발생하면 `RuntimeError("Gemini 연결 안됨 · agy 설치 및 로그인 상태를 확인하세요.")`를 발생시킨다.
  - `GeminiQuotaClient._run`은 `RuntimeError`를 잡아 `("error", str(exc))` 이벤트를 큐에 전달한다.

### 3. 백그라운드 클라이언트 및 진단 모드 종료 조건

- **백그라운드 클라이언트 종료 (코드에서 관찰한 동작):** `GeminiQuotaClient`는 데몬 스레드(`gemini-quota-client`)로 동작하며 `close()`가 호출되면 `self._stop.set()`을 설정한다. 종료 요청 시 60초 대기 중이면 대기를 즉시 끝내고 조회 루프를 종료한다. 이미 진행 중인 `agy` 호출은 즉시 취소되지 않으며, 호출이 완료되거나 타임아웃되면 추가 조회 없이 루프를 종료한다. 조회가 끝났을 때 종료 플래그가 설정되어 있으면 결과를 큐에 넣지 않는다.
- **진단 모드(`--probe --provider gemini`) 종료 (코드에서 관찰한 동작):** `src/main.py`의 `probe()`는 최대 25초(`deadline = time.monotonic() + 25`) 동안 이벤트를 대기한다.
  - `usage` 이벤트를 받으면 종료 코드 `0`을 반환한다. 표준 출력을 사용할 수 있으면 `PASS: agy Gemini five-hour quota, displayed usage {float(_value):.0f}%.`를 출력한다.
  - `error` 이벤트 수신 시 `RuntimeError`로 전환하고, 25초 초과 시 `TimeoutError("Probe timed out.")`를 발생시킨다. 예외 처리에서 종료 코드 `1`을 반환하며, 표준 오류를 사용할 수 있으면 `FAIL: {exc}`를 출력한다.
  - PyInstaller `--windowed` 배포 EXE의 진단 결과는 종료 코드로 확인한다.
  - 정상·실패 여부와 무관하게 `finally` 블록에서 `client.close()`를 호출한다.
