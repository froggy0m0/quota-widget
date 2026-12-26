"""Read Claude's five-hour usage from the local JSON file."""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Any

from quota_details import QuotaSnapshot, QuotaWindow, epoch_window, unavailable_window

POLL_SECONDS = 60


def usage_path() -> Path:
    return Path.home() / ".claude" / "usage-widget" / "usage.json"


def get_five_hour_usage(document: Any, *, now: float | None = None) -> float:
    return get_quota_snapshot(document, now=now).five_hour.used_percent


def get_quota_snapshot(document: Any, *, now: float | None = None) -> QuotaSnapshot:
    if not isinstance(document, dict):
        raise ValueError("Claude 사용률 파일의 형식이 올바르지 않습니다.")
    used = document.get("used_percentage")
    if type(used) not in (int, float) or not 0 <= used <= 100:
        raise ValueError("Claude 사용률 파일의 형식이 올바르지 않습니다.")
    window = epoch_window(float(round(used)), document.get("resets_at"))
    if window.resets_at is None:
        raise ValueError("Claude 사용률 파일의 형식이 올바르지 않습니다.")
    if window.resets_at < (time.time() if now is None else now):
        window = QuotaWindow(0.0, window.resets_at, "available", "elapsed")
    return QuotaSnapshot(window, unavailable_window("unsupported"))


def read_usage() -> float:
    return _read(get_five_hour_usage)


def _read(parse):
    try:
        document = json.loads(usage_path().read_text(encoding="utf-8"))
        return parse(document)
    except (OSError, UnicodeError, ValueError):
        raise RuntimeError("Claude 연결 안됨") from None


class ClaudeQuotaClient:
    def __init__(self, events: queue.Queue[tuple[str, object]]) -> None:
        self.events = events
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="claude-quota-client", daemon=True)

    def start(self, *, details: bool = False) -> None:
        self._details = details
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                event = ("usage", _read(get_quota_snapshot) if self._details else read_usage())
            except RuntimeError as exc:
                event = ("error", str(exc))
            if self._stop.is_set():
                break
            self.events.put(event)
            if self._stop.wait(POLL_SECONDS):
                break
