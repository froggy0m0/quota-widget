from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image


def enable_dpi_awareness() -> None:
    """Set DPI awareness before Tk creates any windows."""
    user = ctypes.WinDLL("user32", use_last_error=True)
    try:
        set_process = user.SetProcessDpiAwarenessContext
        set_thread = user.SetThreadDpiAwarenessContext
    except AttributeError:
        return
    set_process.argtypes = [ctypes.c_void_p]
    set_process.restype = wintypes.BOOL
    set_thread.argtypes = [ctypes.c_void_p]
    set_thread.restype = ctypes.c_void_p
    if not set_process(ctypes.c_void_p(-4)):
        # A host or manifest may already have fixed the process-wide context.
        if not set_thread(ctypes.c_void_p(-4)):
            raise ctypes.WinError(ctypes.get_last_error())


class BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
        ("planes", wintypes.WORD), ("bits", wintypes.WORD),
        ("compression", wintypes.DWORD), ("image_size", wintypes.DWORD),
        ("x_resolution", wintypes.LONG), ("y_resolution", wintypes.LONG),
        ("colors_used", wintypes.DWORD), ("colors_important", wintypes.DWORD),
    ]


class BitmapInfo(ctypes.Structure):
    _fields_ = [("header", BitmapInfoHeader), ("colors", wintypes.DWORD * 1)]


class BlendFunction(ctypes.Structure):
    _fields_ = [("operation", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                ("alpha", ctypes.c_ubyte), ("format", ctypes.c_ubyte)]


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("monitor", wintypes.RECT),
        ("work", wintypes.RECT), ("flags", wintypes.DWORD),
    ]


class LayeredWindow:
    """Present premultiplied RGBA through Windows, with Tk retaining input and menus."""

    def __init__(self, root) -> None:
        self.root = root
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self.user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user.GetAncestor.restype = wintypes.HWND
        self.user.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self.user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.GetWindowRect.restype = wintypes.BOOL
        self.user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self.user.MonitorFromWindow.restype = wintypes.HANDLE
        self.user.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        self.user.MonitorFromPoint.restype = wintypes.HANDLE
        self.user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
        self.user.GetMonitorInfoW.restype = wintypes.BOOL
        self.user.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        self.user.SetWindowPos.restype = wintypes.BOOL
        self.user.GetDpiForWindow.argtypes = [wintypes.HWND]
        self.user.GetDpiForWindow.restype = wintypes.UINT
        self.user.GetDC.argtypes = [wintypes.HWND]
        self.user.GetDC.restype = wintypes.HDC
        self.user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self.user.ReleaseDC.restype = ctypes.c_int
        self.user.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            wintypes.DWORD, ctypes.POINTER(BlendFunction), wintypes.DWORD,
        ]
        self.user.UpdateLayeredWindow.restype = wintypes.BOOL
        self.gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self.gdi.CreateCompatibleDC.restype = wintypes.HDC
        self.gdi.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(BitmapInfo), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        self.gdi.CreateDIBSection.restype = wintypes.HBITMAP
        self.gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
        self.gdi.SelectObject.restype = wintypes.HANDLE
        self.gdi.DeleteObject.argtypes = [wintypes.HANDLE]
        self.gdi.DeleteObject.restype = wintypes.BOOL
        self.gdi.DeleteDC.argtypes = [wintypes.HDC]
        self.gdi.DeleteDC.restype = wintypes.BOOL
        root.update_idletasks()
        self.hwnd = self.user.GetAncestor(root.winfo_id(), 2)
        style = self.user.GetWindowLongPtrW(self.hwnd, -20)
        self.user.SetWindowLongPtrW(self.hwnd, -20, style | 0x00080000)

    def dpi_scale(self) -> float:
        return (self.user.GetDpiForWindow(self.hwnd) or 96) / 96

    def work_area_at(self, x: int, y: int) -> tuple[int, int, int, int]:
        monitor = self.user.MonitorFromPoint(wintypes.POINT(x, y), 2)
        work = self._monitor_work_area(monitor)
        return work.left, work.top, work.right, work.bottom

    def move_popup(self, popup, x: int, y: int) -> None:
        hwnd = self.user.GetAncestor(popup.winfo_id(), 2)
        if not self.user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015):
            raise ctypes.WinError(ctypes.get_last_error())

    def _monitor_work_area(self, monitor):
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        if not self.user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.work

    def window_bounds(self) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        if not self.user.GetWindowRect(self.hwnd, ctypes.byref(rect)):
            raise ctypes.WinError(ctypes.get_last_error())
        return rect.left, rect.top, rect.right, rect.bottom

    def resize(self, width: int, height: int, *, initial: bool = False) -> None:
        x, y, _, _ = self.window_bounds()
        monitor = self.user.MonitorFromWindow(self.hwnd, 2)
        work = self._monitor_work_area(monitor)
        if initial:
            x, y = work.right - width - 24, work.top + 24
        x = min(max(x, work.left), max(work.left, work.right - width))
        y = min(max(y, work.top), max(work.top, work.bottom - height))
        # Tk's negative geometry offsets are measured from the right/bottom edge.
        # SetWindowPos takes signed virtual-desktop coordinates directly.
        self.root.geometry(f"{width}x{height}")
        self.root.update_idletasks()
        self.move(x, y)

    def move(self, x: int, y: int) -> None:
        if not self.user.SetWindowPos(self.hwnd, None, x, y, 0, 0, 0x0015):
            raise ctypes.WinError(ctypes.get_last_error())

    def present(self, frame: Image.Image) -> None:
        width, height = frame.size
        # UpdateLayeredWindow expects premultiplied BGRA, unlike Pillow's straight RGBA.
        pixels = bytearray(frame.tobytes("raw", "BGRA"))
        for index in range(0, len(pixels), 4):
            alpha = pixels[index + 3]
            if alpha < 255:
                for channel in range(3):
                    pixels[index + channel] = (pixels[index + channel] * alpha + 127) // 255
        info = BitmapInfo()
        info.header = BitmapInfoHeader(
            ctypes.sizeof(BitmapInfoHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0
        )
        screen_dc = self.user.GetDC(None)
        memory_dc = self.gdi.CreateCompatibleDC(screen_dc)
        bitmap = None
        previous = None
        try:
            address = ctypes.c_void_p()
            bitmap = self.gdi.CreateDIBSection(memory_dc, ctypes.byref(info), 0,
                                              ctypes.byref(address), None, 0)
            if not bitmap:
                raise ctypes.WinError(ctypes.get_last_error())
            ctypes.memmove(address, bytes(pixels), len(pixels))
            previous = self.gdi.SelectObject(memory_dc, bitmap)
            rect = wintypes.RECT()
            if not self.user.GetWindowRect(self.hwnd, ctypes.byref(rect)):
                raise ctypes.WinError(ctypes.get_last_error())
            destination = wintypes.POINT(rect.left, rect.top)
            source = wintypes.POINT(0, 0)
            size = wintypes.SIZE(width, height)
            blend = BlendFunction(0, 0, 255, 1)
            if not self.user.UpdateLayeredWindow(
                self.hwnd, screen_dc, ctypes.byref(destination), ctypes.byref(size),
                memory_dc, ctypes.byref(source), 0, ctypes.byref(blend), 2,
            ):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if previous:
                self.gdi.SelectObject(memory_dc, previous)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory_dc:
                self.gdi.DeleteDC(memory_dc)
            if screen_dc:
                self.user.ReleaseDC(None, screen_dc)
