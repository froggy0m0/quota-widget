"""Text and placement for the bars tooltip."""

from quota_details import QuotaWindow


def reset_text(window: QuotaWindow, provider: str, now: float) -> str:
    if window.reset_status == "elapsed":
        return "새 캐시 대기"
    if window.reset_status == "missing":
        return "리셋 시각 미제공"
    if window.reset_status == "invalid":
        return "리셋 시각 확인 불가"
    remaining = window.resets_at - now
    if remaining <= 0:
        if provider == "claude":
            return "새 캐시 대기" if remaining < 0 else "1분 미만"
        return "리셋 시각 지남 · 다음 조회 대기"
    minutes = int(remaining // 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}일 {hours}시간"
    if hours:
        return f"{hours}시간 {minutes}분"
    return f"{minutes}분" if minutes else "1분 미만"


def window_row(period: str, window: QuotaWindow, provider: str, now: float,
               stale: bool) -> tuple[str, str, str, str]:
    if window.used_percent is None:
        message = {
            "unsupported": "미제공", "missing": "응답에 없음", "invalid": "값 확인 불가",
        }[window.status]
        return period, "—", "—", message
    used = f"{window.used_percent:.0f}"
    return period, f"{used}%", f"{100 - int(used)}%", (
        "—" if stale else reset_text(window, provider, now)
    )


def popup_position(pointer: tuple[int, int], size: tuple[int, int],
                   work: tuple[int, int, int, int], gap: int, *,
                   panel: tuple[int, int, int, int] | None = None) -> tuple[int, int]:
    x, y = pointer
    width, height = size
    left, top, right, bottom = work
    if panel is not None:
        panel_left, panel_top, panel_right, panel_bottom = panel
        align_x = min(max(panel_left, left), max(left, right - width))
        align_y = min(max(panel_top, top), max(top, bottom - height))
        for spacing in (gap, 0):
            for px, py in (
                (align_x, panel_top - spacing - height),
                (panel_left - spacing - width, align_y),
                (panel_right + spacing, align_y),
                (align_x, panel_bottom + spacing),
            ):
                if left <= px <= right - width and top <= py <= bottom - height:
                    return px, py

    xs = (x - gap - width, x + gap)
    ys = (y - gap - height, y + gap)
    for py in ys:
        for px in xs:
            if left <= px <= right - width and top <= py <= bottom - height:
                return px, py
    candidates = [
        (min(max(px, left), max(left, right - width)),
         min(max(py, top), max(top, bottom - height)))
        for py in ys for px in xs
    ]
    return next(
        ((px, py) for px, py in candidates
         if not (px <= x < px + width and py <= y < py + height)),
        candidates[0],
    )
