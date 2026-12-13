"""Read the Gemini model group's five-hour quota from Antigravity CLI."""

from __future__ import annotations

import json
import queue
import subprocess
import threading

POLL_SECONDS = 60


def get_five_hour_usage(document: dict) -> float:
    try:
        if document["status"] != "SUCCESS" or document["command"]["name"] != "usage":
            raise ValueError
        for group in document["command"]["data"]["groups"]:
            for bucket in group["buckets"]:
                if bucket["id"] == "gemini-5h" and bucket["window"] == "5h":
                    remaining = bucket["remaining_fraction"]
                    if type(remaining) in (int, float) and 0 <= remaining <= 1:
                        return round((1 - remaining) * 100, 8)
                    raise ValueError
    except (KeyError, TypeError, ValueError):
        pass
    raise ValueError("Gemini 5시간 사용률을 확인할 수 없습니다.")


def read_usage() -> float:
    try:
        result = subprocess.run(
            ["agy", "usage", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return get_five_hour_usage(json.loads(result.stdout))
    except FileNotFoundError:
        raise RuntimeError("Antigravity CLI(agy)를 찾을 수 없습니다.") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RuntimeError("Gemini 연결 안됨 · agy 설치 및 로그인 상태를 확인하세요.") from None


class GeminiQuotaClient:
    def __init__(self, events: queue.Queue[tuple[str, object]]) -> None:
        self.events = events
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="gemini-quota-client", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                event = ("usage", read_usage())
            except RuntimeError as exc:
                event = ("error", str(exc))
            if not self._stop.is_set():
                self.events.put(event)
            if self._stop.wait(POLL_SECONDS):
                break
