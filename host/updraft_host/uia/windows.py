"""The other windows that are open, and bringing one of them to the front.

Read-only Win32 lookups apart from ``focus``. Windows lets a program put a window in front only if it
already is in front itself, or shares an input queue with the thread that is; ``AttachThreadInput`` joins the
two queues for a moment, which is the documented way for one program to hand the front over.
"""

from __future__ import annotations

import ctypes
import functools
import os
import time
from collections import Counter
from collections.abc import Callable, Collection
from ctypes import wintypes

from updraft_protocol import OpenWindow

from updraft_host.input import allowlist

MAX_WINDOWS = 20
MAX_TITLE = 80
_SW_RESTORE = 9
_DWMWA_CLOAKED = 14
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x80


@functools.cache
def _libs() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-enumwindows (top-level, front first)
    user32.EnumWindows.argtypes = [_Callback, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-ishungappwindow
    for name in (
        "IsWindowVisible",
        "IsIconic",
        "GetWindowTextLengthW",
        "BringWindowToTop",
        "IsHungAppWindow",
    ):
        function = getattr(user32, name)
        function.argtypes, function.restype = [wintypes.HWND], ctypes.c_int
    user32.GetWindowLongW.argtypes, user32.GetWindowLongW.restype = (
        [wintypes.HWND, ctypes.c_int],
        wintypes.LONG,
    )
    user32.ShowWindowAsync.argtypes, user32.ShowWindowAsync.restype = (
        [wintypes.HWND, ctypes.c_int],
        wintypes.BOOL,
    )
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-attachthreadinput
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    # https://learn.microsoft.com/windows/win32/api/dwmapi/nf-dwmapi-dwmgetwindowattribute (0 is S_OK)
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    return user32, kernel32, dwmapi


_Callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _shown() -> list[int]:
    """Handles of the windows a person would call open, front to back, minimised ones included."""
    user32, _kernel32, dwmapi = _libs()
    found: list[int] = []

    def visit(hwnd: int, _data: int) -> bool:
        cloaked = wintypes.DWORD(0)  # a Store app that is suspended, or a window on another desktop
        dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if (
            user32.IsWindowVisible(hwnd)
            and user32.GetWindowTextLengthW(hwnd)
            and not cloaked.value
            and not user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW
        ):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(_Callback(visit), 0)
    return found


def _look(hwnd: int) -> allowlist.TargetWindow | None:
    pid = allowlist.window_pid(hwnd)
    if pid is None:
        return None
    return allowlist.TargetWindow(hwnd, pid, allowlist.window_title(hwnd), allowlist.process_name(pid))


def open_windows(
    apps: Collection[str],
    current: int,
    *,
    shown: Callable[[], list[int]] = _shown,
    look: Callable[[int], allowlist.TargetWindow | None] = _look,
) -> list[OpenWindow]:
    """The windows Updraft may switch to, without ``current``. An app it may not act in is left out, so its
    titles never reach a model (INV-8). A title is given only when one app has several windows: titles hold
    mail subjects and document names, and mostly the app's name is enough."""
    found = []
    for hwnd in shown():
        window = look(hwnd)
        if window is None or window.pid == os.getpid() or not allowlist.allowed(window, apps):
            continue
        if allowlist.is_shell_window(window):
            continue
        found.append(window)
    several = Counter(w.process.lower() for w in found)
    found = [w for w in found if w.hwnd != current][:MAX_WINDOWS]
    return [
        OpenWindow(
            wid=f"w{number}",
            hwnd=w.hwnd,
            process=w.process,
            title=" ".join(w.title.split())[:MAX_TITLE] if several[w.process.lower()] > 1 else "",
        )
        for number, w in enumerate(found, 1)
    ]


def focus(hwnd: int, check: Callable[[], None], *, timeout_s: float = 2.0) -> bool:
    """Bring ``hwnd`` to the front, restoring it if it is minimised. True only once it really is in front.
    ``check`` raises once the session is paused; it is asked before every step that shows (INV-2)."""
    user32, kernel32, _dwmapi = _libs()
    if user32.IsHungAppWindow(hwnd) or user32.IsHungAppWindow(user32.GetForegroundWindow()):
        return False  # joining the queue of a window that does not answer would hang us too
    check()
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, _SW_RESTORE)
        time.sleep(0.2)
        check()
    if not allowlist.bring_to_front(hwnd) or user32.GetForegroundWindow() != hwnd:
        check()
        ours = kernel32.GetCurrentThreadId()
        front = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        joined = front not in (0, ours) and user32.AttachThreadInput(ours, front, True)
        try:
            user32.BringWindowToTop(hwnd)
            allowlist.bring_to_front(hwnd)
        finally:
            if joined:
                user32.AttachThreadInput(ours, front, False)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        check()
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False
