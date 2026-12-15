"""Thin ctypes wrappers for the two Win32 things the overlay layer needs (INV-11).

In plain words:

* A Windows window has a bag of "extended style" bits. We flip three of them:
  - WS_EX_TRANSPARENT: mouse clicks fall through the window to whatever is underneath.
  - WS_EX_NOACTIVATE: clicking or showing the window never makes it the active window, so it cannot
    steal keyboard focus from the app the agent (or the user) is working in.
  - WS_EX_TOOLWINDOW: keeps it out of Alt+Tab and the taskbar.
* ``SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`` tells the compositor to leave this window out
  of screen captures (Windows.Graphics.Capture, Desktop Duplication, screenshots). The window is still
  visible to the person at the screen, but invisible to the agent. We always READ the value back, because a
  call that returned success but did not stick would silently break INV-11.

Nothing here talks to Qt. ``window.py`` does that.
"""

from __future__ import annotations

import ctypes
import functools
import os
import sys
from ctypes import wintypes

GWL_EXSTYLE = -20

WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011

# WDA_EXCLUDEFROMCAPTURE arrived in Windows 10 version 2004 (build 19041). Older builds treat it as an
# error or fall back to a black rectangle, neither of which satisfies INV-11, so we refuse to run there.
MIN_BUILD_EXCLUDE_FROM_CAPTURE = 19041


class OverlayError(RuntimeError):
    """A Win32 call failed or did not take effect. Callers must not show the window."""


HWND_TOPMOST = -1
SW_HIDE = 0


@functools.cache
def _lib() -> ctypes.WinDLL:
    if sys.platform != "win32":
        raise OverlayError("overlay window styles are Windows-only")
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise OverlayError("64-bit Python is required (GetWindowLongPtrW does not exist in 32-bit user32)")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    # The *Ptr variants hold a pointer-sized value (64 bits here); the plain GetWindowLongW would truncate.
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    return user32


def windows_build() -> int:
    return sys.getwindowsversion().build if sys.platform == "win32" else 0


def require_capture_exclusion_support() -> None:
    build = windows_build()
    if build < MIN_BUILD_EXCLUDE_FROM_CAPTURE:
        raise OverlayError(
            f"Windows build {build} cannot exclude windows from capture "
            f"(needs {MIN_BUILD_EXCLUDE_FROM_CAPTURE})"
        )


def _check_hwnd(user32: ctypes.WinDLL, hwnd: int, *, own: bool = True) -> wintypes.HWND:
    """A live window handle. By default it must also belong to THIS process: these helpers change window
    behaviour, and must never be able to make another application's window click-through or hidden."""
    if not hwnd or not user32.IsWindow(hwnd):
        raise OverlayError("not a live window handle")
    if own:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value != os.getpid():
            raise OverlayError("window belongs to another process")
    return wintypes.HWND(hwnd)


PAUSE_EVENT_NAME = "Local\\UpdraftPause"  # the guard process creates it; docs/ARCHITECTURE.md
EVENT_MODIFY_STATE = 0x0002


def set_pause_event() -> bool:
    """Last-resort pause: signal the guard's named pause event directly. Only ever moves toward SAFE (the
    host executor refuses all input while it is set, INV-2). Opens an existing event, never creates one, and
    does no I/O, so it is safe to call from a failure path. Returns False if it could not be signalled."""
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, PAUSE_EVENT_NAME)
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def is_window_visible(hwnd: int) -> bool:
    user32 = _lib()
    return bool(hwnd) and bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(wintypes.HWND(hwnd)))


def hide_window(hwnd: int) -> None:
    """Hide at the Win32 level, whatever Qt thinks. Used by the fail-closed path."""
    user32 = _lib()
    user32.ShowWindow(_check_hwnd(user32, hwnd), SW_HIDE)


def set_topmost(hwnd: int) -> None:
    """WS_EX_TOPMOST cannot be set with SetWindowLongPtr (it is silently ignored); it needs SetWindowPos."""
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
    if not user32.SetWindowPos(handle, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0, flags):
        raise OverlayError(f"SetWindowPos(HWND_TOPMOST) failed (error {ctypes.get_last_error()})")


def get_display_affinity(hwnd: int) -> int:
    user32 = _lib()
    value = wintypes.DWORD(0)
    if not user32.GetWindowDisplayAffinity(_check_hwnd(user32, hwnd), ctypes.byref(value)):
        raise OverlayError(f"GetWindowDisplayAffinity failed (error {ctypes.get_last_error()})")
    return int(value.value)


def exclude_from_capture(hwnd: int) -> None:
    """Hide the window from every capture API, then read it back. Raises OverlayError on any doubt."""
    require_capture_exclusion_support()
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    if not user32.SetWindowDisplayAffinity(handle, WDA_EXCLUDEFROMCAPTURE):
        # Typical cause: the window belongs to another process (Windows only lets the owner call this).
        raise OverlayError(f"SetWindowDisplayAffinity failed (error {ctypes.get_last_error()})")
    if get_display_affinity(hwnd) != WDA_EXCLUDEFROMCAPTURE:
        raise OverlayError("display affinity did not stick")


def is_excluded_from_capture(hwnd: int) -> bool:
    try:
        return get_display_affinity(hwnd) == WDA_EXCLUDEFROMCAPTURE
    except OverlayError:
        return False


def get_ex_style(hwnd: int) -> int:
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    ctypes.set_last_error(0)
    value = int(user32.GetWindowLongPtrW(handle, GWL_EXSTYLE))
    if (
        value == 0 and ctypes.get_last_error() != 0
    ):  # 0 is a valid style word; only the error code says failure
        raise OverlayError(f"GetWindowLongPtrW failed (error {ctypes.get_last_error()})")
    return value & 0xFFFFFFFF


def set_ex_style_bits(hwnd: int, *, add: int = 0, remove: int = 0) -> int:
    """Set and clear extended-style bits, then read the result back. Returns the new style."""
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    current = get_ex_style(hwnd)
    wanted = (current | add) & ~remove & 0xFFFFFFFF
    # SetWindowLongPtrW returns the old value, and 0 is also a legitimate old value, so a zero return is
    # only an error if GetLastError says so. Clear the error first.
    ctypes.set_last_error(0)
    previous = user32.SetWindowLongPtrW(handle, GWL_EXSTYLE, wanted)
    if previous == 0 and ctypes.get_last_error() != 0:
        raise OverlayError(f"SetWindowLongPtrW failed (error {ctypes.get_last_error()})")
    now = get_ex_style(hwnd)
    if (now & add) != add or (now & remove) != 0:
        raise OverlayError(f"extended style did not take: wanted +{add:#x} -{remove:#x}, have {now:#x}")
    apply_frame_changed(hwnd)
    return now


def apply_frame_changed(hwnd: int) -> None:
    """Tell Windows the style bits changed so it re-reads them. Does not move, resize, reorder or activate."""
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    if not user32.SetWindowPos(handle, None, 0, 0, 0, 0, flags):
        raise OverlayError(f"SetWindowPos failed (error {ctypes.get_last_error()})")
