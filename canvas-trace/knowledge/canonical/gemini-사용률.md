---
type: Canonical
title: Gemini 5시간 사용률 표시
description: Antigravity CLI에서 조회한 Gemini 5시간·주간 사용률을 위젯에 표시하는 기준과 입출력 계약, 예외·종료 조건, 적용 범위를 정의한다.
---

## 적용 범위

- **공급자 지원:** 위젯 공급자 목록에 `gemini`(`Gemini`)를 포함한다. 우클릭 메뉴, 실행 인자(`--provider gemini`), 진단 모드(`--probe --provider gemini`)에서 Gemini를 선택·점검할 수 있다.
- **실행 환경 조건:** Windows에서 Antigravity CLI 1.5.22 이상이 설치되어 `PATH`에서 `agy`를 실행할 수 있어야 하며, Google 계정에 로그인된 상태여야 한다.

근거 · [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-%EC%82%AC%EC%9A%A9%EB%A5%A0.md) (요구사항과 작업 범위, Windows EXE 검증 기준)

## 입출력 계약

### 1. 데이터 출처 및 입력 스키마

`agy usage --json` 응답의 최상위 `status == "SUCCESS"`와 `command.name == "usage"`를 확인한 뒤 `command.data.groups[].buckets[]`에서 5시간 및 주간 창 데이터를 읽는다. 각 버킷의 `remaining_fraction`은 `int` 또는 `float`이며 `0 <= remaining_fraction <= 1` 범위여야 한다.

- **5시간 창:** `id: "gemini-5h"`, `window: "5h"` 버킷의 `remaining_fraction`과 `reset_time`을 사용한다.
- **주간 창:** `id: "gemini-weekly"`, `window: "weekly"` 버킷의 `remaining_fraction`과 `reset_time`을 사용한다. 5시간 값이 없거나 무효하면 조회 실패로 처리하고, 5시간이 유효할 때 주간 창이 없거나 사용률 형식이 잘못된 경우는 정상 처리하며 상세 표에 각각 `응답에 없음`·`값 확인 불가`로 표시한다.
- **비대상 버킷 무시:** `id`나 `window`가 없거나 대상(`gemini-5h`, `gemini-weekly`)과 무관한 버킷 항목은 건너뛰고 대상 버킷만 조회한다.

근거 · [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-%EC%82%AC%EC%9A%A9%EB%A5%A0.md) (REASONS 1·Gemini 사용량 데이터 출처), [2026-12-26_막대-패널-호버-상세정보.md](../canvases/2026-12-26_%EB%A7%89%EB%8C%80-%ED%8C%A8%EB%84%90-%ED%98%B8%EB%B2%84-%EC%83%81%EC%84%B8%EC%A0%95%EB%B3%B4.md) (요구사항과 작업 범위, REASONS 3·사용률·잔여율 계산 및 누락·실패 상태 표기)

### 2. 사용률 계산 및 출력

- **표시값 기준:** `(1 - remaining_fraction) × 100`을 계산해 위젯에 정수 퍼센트로 표시한다. 예를 들어 `remaining_fraction`이 `0.92`이면 `8%`를 표시한다.
- **테마별 툴팁:** 데모가 아닌 상태에서 `사슴 · 숫자` 툴팁 기본 문구는 `"Gemini 5시간 사용률 · 1분 간격 조회"`이며, `사슴 · 말풍선`에서는 표시 중인 공급자별 상태 요약을 표시한다. `막대 패널`에서는 5시간·주간 상세 표를 표시한다([막대 패널 호버 상세정보 표시](%EB%A7%89%EB%8C%80-%ED%8C%A8%EB%84%90-%ED%98%B8%EB%B2%84-%EC%83%81%EC%84%B8%EC%A0%95%EB%B3%B4.md)).
- **하위 호환:** `get_five_hour_usage()`와 `read_usage()`는 5시간 사용률 숫자를 반환하고, 기본 `start()` 클라이언트는 큐에 `("usage", 숫자)` 이벤트를 전달한다.

근거 · [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-%EC%82%AC%EC%9A%A9%EB%A5%A0.md) (Windows EXE 검증 기준, REASONS 1·Gemini 사용량 데이터 출처), [2026-12-26_막대-패널-호버-상세정보.md](../canvases/2026-12-26_%EB%A7%89%EB%8C%80-%ED%8C%A8%EB%84%90-%ED%98%B8%EB%B2%84-%EC%83%81%EC%84%B8%EC%A0%95%EB%B3%B4.md) (REASONS 1·막대 패널 호버 범위와 정본 대체, REASONS 2·상세 스냅샷 모델과 하위 호환)

### 3. 폴링 및 프로세스 실행 방식

- **폴링·타임아웃·콘솔 숨김:** `agy usage --json` 조회가 완료된 뒤 60초를 기다린다. 호출마다 20초 타임아웃을 적용하며 Windows에서는 콘솔 창을 숨겨 실행한다.

근거 · [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-%EC%82%AC%EC%9A%A9%EB%A5%A0.md) (REASONS 2·CLI 폴링 방식과 콘솔 창 숨김)

## 예외와 종료 조건

### 1. 조회 실패 시 표시 초기화

- **표시 초기화 정책:** 조회에 실패하거나 `agy`를 사용할 수 없을 때는 Codex와 달리 이전 사용률과 상세 수치를 유지하지 않고 비워 `—`를 표시한다.
- **예외 변환 및 오류 메시지:** 5시간 사용률 검증 실패 시 `ValueError("Gemini 5시간 사용률을 확인할 수 없습니다.")`, `agy` 실행 파일 미발견 시 `RuntimeError("Antigravity CLI(agy)를 찾을 수 없습니다.")`, 그 외 조회·파싱·타임아웃·비정상 종료 시 `RuntimeError("Gemini 연결 안됨 · agy 설치 및 로그인 상태를 확인하세요.")`로 변환하며, 백그라운드 클라이언트는 `RuntimeError`를 `("error", str(exc))` 이벤트로 큐에 전달한다.

근거 · [2026-12-13_gemini-사용률.md](../canvases/2026-12-13_gemini-%EC%82%AC%EC%9A%A9%EB%A5%A0.md) (요구사항과 작업 범위, REASONS 3·오류·미연결 시 `—` 초기화 정책), [2026-12-26_막대-패널-호버-상세정보.md](../canvases/2026-12-26_%EB%A7%89%EB%8C%80-%ED%8C%A8%EB%84%90-%ED%98%B8%EB%B2%84-%EC%83%81%EC%84%B8%EC%A0%95%EB%B3%B4.md) (REASONS 3·사용률·잔여율 계산 및 누락·실패 상태 표기)

### 2. 백그라운드 클라이언트 및 진단 모드 종료 조건

- **백그라운드 클라이언트 종료:** 종료 요청 시 60초 대기를 즉시 중단하고, 진행 중인 Gemini 조회도 취소한다. Windows에서는 살아 있는 소유 CLI 프로세스 기준으로 후손 포함 트리 종료를 시도한 뒤 정리하며(부모가 이미 종료돼 후손만 남았거나 트리 종료가 실패하면 후손 종료는 보장하지 않는다), 종료 요청 이후의 조회 결과는 반영하지 않는다.
- **진단 모드(`--probe --provider gemini`) 종료:** 최대 25초 동안 이벤트를 대기한다. `usage` 이벤트 수신 시 종료 코드 `0`을 반환하고 표준 출력을 사용할 수 있으면 `PASS: agy Gemini five-hour quota, displayed usage {사용률}%.`를 출력한다. `error` 이벤트 수신이나 25초 초과 시 종료 코드 `1`을 반환하고 표준 오류를 사용할 수 있으면 `FAIL: {오류}`를 출력하며, 정상·실패 여부와 무관하게 클라이언트를 정리한다.

근거 · [2026-12-19_다중-공급자-표시.md](../canvases/2026-12-19_%EB%8B%A4%EC%A4%91-%EA%B3%B5%EA%B8%89%EC%9E%90-%ED%91%9C%EC%8B%9C.md) (REASONS 6·조회 중 프로세스 종료와 메뉴 용어), [2026-12-26_막대-패널-호버-상세정보.md](../canvases/2026-12-26_%EB%A7%89%EB%8C%80-%ED%8C%A8%EB%84%90-%ED%98%B8%EB%B2%84-%EC%83%81%EC%84%B8%EC%A0%95%EB%B3%B4.md) (REASONS 2·상세 스냅샷 모델과 하위 호환)
