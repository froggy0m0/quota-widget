"""Read the Gemini model group's five-hour quota from Antigravity CLI."""

from __future__ import annotations

from datetime import datetime
import json
import queue
import subprocess
import threading

from process_cleanup import terminate_process
from quota_details import QuotaSnapshot, QuotaWindow, unavailable_window

POLL_SECONDS = 60


def _find_bucket(document: dict, bucket_id: str, window: str) -> dict | None:
    if document["status"] != "SUCCESS" or document["command"]["name"] != "usage":
        raise ValueError
    for group in document["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            if isinstance(bucket, dict) and bucket.get("id") == bucket_id and bucket.get("window") == window:
                return bucket
    return None


def _used_percentage(bucket: dict) -> float:
    remaining = bucket["remaining_fraction"]
    if type(remaining) not in (int, float) or not 0 <= remaining <= 1:
        raise ValueError
    return round((1 - remaining) * 100, 8)


def _five_hour_bucket(document: dict) -> tuple[dict, float]:
    try:
        bucket = _find_bucket(document, "gemini-5h", "5h")
        if bucket is not None:
            return bucket, _used_percentage(bucket)
    except (KeyError, TypeError, ValueError):
        pass
    raise ValueError("Gemini 5시간 사용률을 확인할 수 없습니다.")


def get_five_hour_usage(document: dict) -> float:
    return _five_hour_bucket(document)[1]


def _window(bucket: dict, used: float) -> QuotaWindow:
    reset = bucket.get("reset_time")
    if reset is None or reset == "":
        return QuotaWindow(used, None, "available", "missing")
    try:
        instant = datetime.fromisoformat(reset)
        if instant.utcoffset() is None:
            raise ValueError
        return QuotaWindow(used, instant.timestamp(), "available", "available")
    except (TypeError, ValueError, OverflowError, OSError):
        return QuotaWindow(used, None, "available", "invalid")


def get_quota_snapshot(document: dict) -> QuotaSnapshot:
    bucket, used = _five_hour_bucket(document)
    five_hour = _window(bucket, used)
    try:
        bucket = _find_bucket(document, "gemini-weekly", "weekly")
        weekly = (_window(bucket, _used_percentage(bucket)) if bucket is not None
                  else unavailable_window("missing"))
    except (KeyError, TypeError, ValueError):
        weekly = unavailable_window("invalid")
    return QuotaSnapshot(five_hour, weekly)


def read_usage(*, start_process=subprocess.Popen) -> float:
    return _read(get_five_hour_usage, start_process)


def _read(parse, start_process):
    process = None
    try:
        process = start_process(
            ["agy", "usage", "--json"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        stdout, _ = process.communicate(timeout=20)
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, process.args)
        return parse(json.loads(stdout))
    except FileNotFoundError:
        raise RuntimeError("Antigravity CLI(agy)를 찾을 수 없습니다.") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RuntimeError("Gemini 연결 안됨 · agy 설치 및 로그인 상태를 확인하세요.") from None
    finally:
        if process is not None:
            try:
                terminate_process(process)
            except Exception:
                # Best-effort cleanup must preserve the query result or error.
                pass


class GeminiQuotaClient:
    def __init__(self, events: queue.Queue[tuple[str, object]]) -> None:
        self.events = events
        self._stop = threading.Event()
        self._process_lock = threading.Lock()
        self._process = None
        self._thread = threading.Thread(target=self._run, name="gemini-quota-client", daemon=True)

    def start(self, *, details: bool = False) -> None:
        self._details = details
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        with self._process_lock:
            process, self._process = self._process, None
        try:
            if process is not None:
                terminate_process(process)
        finally:
            self._thread.join(timeout=2)

    def _start_process(self, *args, **kwargs):
        with self._process_lock:
            if self._stop.is_set():
                raise RuntimeError("Gemini 조회가 종료됐습니다.")
            self._process = subprocess.Popen(*args, **kwargs)
            return self._process

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                value = (_read(get_quota_snapshot, self._start_process) if self._details
                         else read_usage(start_process=self._start_process))
                event = ("usage", value)
            except RuntimeError as exc:
                event = ("error", str(exc))
            finally:
                with self._process_lock:
                    self._process = None
            if not self._stop.is_set():
                self.events.put(event)
            if self._stop.wait(POLL_SECONDS):
                break
