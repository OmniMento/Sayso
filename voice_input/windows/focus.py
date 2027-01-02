"""Place and activate dictation windows on Windows."""

import ctypes
from ctypes import wintypes


user32 = ctypes.WinDLL("user32")
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
user32.IsWindow.argtypes = (wintypes.HWND,)
user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.SetWindowPos.argtypes = (
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
GA_ROOT = 2
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work_area", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))


def foreground_window() -> int | None:
    return user32.GetForegroundWindow()


def monitor_work_area(window: int | None) -> wintypes.RECT | None:
    flag = MONITOR_DEFAULTTONEAREST if window else MONITOR_DEFAULTTOPRIMARY
    monitor = user32.MonitorFromWindow(window, flag)
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return info.work_area
    return None


def center_window(widget_id: int, area: wintypes.RECT) -> None:
    window = user32.GetAncestor(widget_id, GA_ROOT)
    bounds = wintypes.RECT()
    if window and user32.GetWindowRect(window, ctypes.byref(bounds)):
        x = area.left + max(0, (area.right - area.left - (bounds.right - bounds.left)) // 2)
        y = area.top + max(0, (area.bottom - area.top - (bounds.bottom - bounds.top)) // 2)
        user32.SetWindowPos(window, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)


def activate_window(widget_id: int) -> None:
    window = user32.GetAncestor(widget_id, GA_ROOT)
    foreground = foreground_window()
    if not window or foreground == window:
        return
    if user32.SetForegroundWindow(window) or not foreground:
        return
    # Briefly share the foreground thread's input queue to activate a review
    # opened by a global shortcut while this app was in the background.
    own_thread = user32.GetWindowThreadProcessId(window, None)
    foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
    if own_thread != foreground_thread and user32.AttachThreadInput(own_thread, foreground_thread, True):
        try:
            user32.SetForegroundWindow(window)
        finally:
            user32.AttachThreadInput(own_thread, foreground_thread, False)


def restore_window(widget_id: int, previous: int) -> None:
    window = user32.GetAncestor(widget_id, GA_ROOT)
    if window and foreground_window() == window and user32.IsWindow(previous):
        user32.SetForegroundWindow(previous)
