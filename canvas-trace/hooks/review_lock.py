"""Linux file lock and bounded waiting for canonical review."""

import fcntl
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator


WAIT_SECONDS = 128
CHECK_INTERVALS = (1, 2, 4, 8, 16, 32, 64, 1)


@contextmanager
def open_review_lock(result_file: Path) -> Iterator[BinaryIO]:
    result_file.parent.mkdir(parents=True, exist_ok=True)
    with result_file.with_suffix(".lock").open("a+b") as lock:
        yield lock


def try_lock(lock: BinaryIO, mode: int) -> bool:
    try:
        fcntl.flock(lock, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def wait_for_review(lock: BinaryIO, commit_sha: str) -> bool:
    if try_lock(lock, fcntl.LOCK_SH):
        return True

    print(
        f"[pre-push] 커밋 {commit_sha}의 정본 갱신 여부를 CLI가 확인·처리하고 있습니다.",
        file=sys.stderr,
    )
    started = time.monotonic()
    scheduled = 0
    interactive = sys.stderr.isatty()
    last_second = -1

    def show_progress(attempt: int) -> None:
        elapsed = min(int(time.monotonic() - started), WAIT_SECONDS)
        message = (
            f"경과 시간 {elapsed}초 / 최대 {WAIT_SECONDS}초 대기 "
            f"(상태 확인 retry {attempt}/{len(CHECK_INTERVALS)})"
        )
        if interactive:
            print(f"\r{message}\x1b[K", file=sys.stderr, end="", flush=True)
        else:
            print(message, file=sys.stderr)

    try:
        for attempt, interval in enumerate(CHECK_INTERVALS, start=1):
            scheduled += interval
            while True:
                elapsed = time.monotonic() - started
                if elapsed >= scheduled:
                    break
                if interactive and int(elapsed) != last_second:
                    show_progress(attempt - 1)
                    last_second = int(elapsed)
                delay = scheduled - elapsed
                time.sleep(min(delay, last_second + 1 - elapsed) if interactive else delay)
            acquired = try_lock(lock, fcntl.LOCK_SH)
            show_progress(attempt)
            last_second = int(time.monotonic() - started)
            if acquired:
                return True
    finally:
        if interactive:
            print(file=sys.stderr)
    return False
