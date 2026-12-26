import unittest

from quota_details import epoch_window
from quota_tooltip import popup_position, reset_text


class QuotaTooltipTests(unittest.TestCase):
    def test_reset_format_and_missing_or_invalid_timestamps(self):
        now = 1000
        for delta, expected in (
            (187200, "2일 4시간"),
            (4320, "1시간 12분"),
            (2040, "34분"),
            (1, "1분 미만"),
            (0, "리셋 시각 지남 · 다음 조회 대기"),
            (-1, "리셋 시각 지남 · 다음 조회 대기"),
        ):
            with self.subTest(delta=delta):
                self.assertEqual(reset_text(epoch_window(42, now + delta), "codex", now), expected)
        self.assertEqual(reset_text(epoch_window(42, now), "claude", now), "1분 미만")
        self.assertEqual(reset_text(epoch_window(0, None), "gemini", now), "리셋 시각 미제공")
        self.assertEqual(reset_text(epoch_window(0, True), "gemini", now), "리셋 시각 확인 불가")

    def test_position_prefers_above_left_and_flips_to_avoid_pointer(self):
        work = (-1200, -800, 0, -40)
        size = (240, 180)
        for pointer, expected in (
            ((-500, -300), (-752, -492)),
            ((-1190, -790), (-1178, -778)),
            ((-1, -41), (-253, -233)),
        ):
            with self.subTest(pointer=pointer):
                self.assertEqual(popup_position(pointer, size, work, 12), expected)

    def test_position_avoids_panel_near_top_and_left_work_area_edges(self):
        work = (-1200, -800, 0, -40)
        for panel, pointer, expected in (
            ((-1180, -790, -1030, -620), (-1035, -630), (-1018, -790)),
            ((-200, -790, -50, -620), (-55, -630), (-452, -790)),
            ((-1180, -790, -40, -620), (-100, -630), (-1180, -608)),
        ):
            with self.subTest(panel=panel):
                self.assertEqual(popup_position(pointer, (240, 180), work, 12, panel=panel),
                                 expected)
