"""Normalized quota data shared by the polling clients and the widget."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class QuotaWindow:
    used_percent: float | None
    resets_at: float | None
    status: str
    reset_status: str


@dataclass(frozen=True)
class QuotaSnapshot:
    five_hour: QuotaWindow
    weekly: QuotaWindow


def unavailable_window(status: str) -> QuotaWindow:
    return QuotaWindow(None, None, status, "missing")


def epoch_window(used: float, reset: object) -> QuotaWindow:
    if reset is None:
        return QuotaWindow(used, None, "available", "missing")
    if type(reset) in (int, float):
        try:
            if isfinite(reset):
                return QuotaWindow(used, float(reset), "available", "available")
        except OverflowError:
            pass
    return QuotaWindow(used, None, "available", "invalid")
