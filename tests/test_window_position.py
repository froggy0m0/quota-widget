import ctypes
from ctypes import wintypes
import unittest
from unittest.mock import Mock

from layered_window import LayeredWindow, MonitorInfo


class WindowPositionTests(unittest.TestCase):
    def surface(self, position, work):
        surface = LayeredWindow.__new__(LayeredWindow)
        surface.root = Mock()
        surface.user = Mock()
        surface.hwnd = 123
        surface.move = Mock()

        def window_rect(_hwnd, pointer):
            rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
            rect.left, rect.top = position
            rect.right, rect.bottom = position[0] + 148, position[1] + 174
            return True

        def monitor_info(_monitor, pointer):
            info = ctypes.cast(pointer, ctypes.POINTER(MonitorInfo)).contents
            info.work = wintypes.RECT(*work)
            return True

        surface.user.GetWindowRect.side_effect = window_rect
        surface.user.GetMonitorInfoW.side_effect = monitor_info
        return surface

    def test_resizing_keeps_negative_secondary_monitor_coordinates(self):
        for position, work in [
            ((-1800, 200), (-1920, 0, 0, 1040)),
            ((300, -900), (0, -1080, 1920, 0)),
            ((2200, 200), (1920, 0, 3840, 1040)),
        ]:
            with self.subTest(position=position):
                surface = self.surface(position, work)
                surface.resize(284, 132)
                surface.move.assert_called_once_with(*position)
                surface.root.geometry.assert_called_once_with("284x132")

    def test_overflow_is_clamped_on_current_monitor(self):
        surface = self.surface((-100, 900), (-1920, 0, 0, 1040))
        surface.resize(284, 174)
        surface.move.assert_called_once_with(-284, 866)


if __name__ == "__main__":
    unittest.main()
