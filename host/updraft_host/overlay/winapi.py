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


class MONITORINFO(ctypes.Structure):
    # https://learn.microsoft.com/windows/win32/api/winuser/ns-winuser-monitorinfo
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    )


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
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [wintypes.POINT]  # POINT is passed by value
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = wintypes.HANDLE
    user32.GetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN]
    user32.GetWindowRgn.restype = ctypes.c_int
    user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetLayeredWindowAttributes.restype = wintypes.BOOL
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    return user32


@functools.cache
def _gdi32() -> ctypes.WinDLL:
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    return gdi32


@functools.cache
def _kernel32() -> ctypes.WinDLL:
    if sys.platform != "win32":
        raise OverlayError("named events are Windows-only")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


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
    kernel32 = _kernel32()
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, PAUSE_EVENT_NAME)
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102


def pause_event_state() -> bool | None:
    """Read the guard's pause event without changing it: True = paused, False = running, None = unknown.

    https://learn.microsoft.com/windows/win32/api/synchapi/nf-synchapi-openeventw and WaitForSingleObject
    with a zero timeout. ``None`` means the event does not exist (the guard process is not running) or could
    not be read; callers must treat that as PAUSED, because no guard means no hard stop (INV-2, INV-3)."""
    if sys.platform != "win32":
        return None
    kernel32 = _kernel32()
    handle = kernel32.OpenEventW(SYNCHRONIZE, False, PAUSE_EVENT_NAME)
    if not handle:
        return None
    try:
        result = kernel32.WaitForSingleObject(handle, 0)
    finally:
        kernel32.CloseHandle(handle)
    if result == WAIT_OBJECT_0:
        return True
    if result == WAIT_TIMEOUT:
        return False
    return None


def foreground_window_pid() -> int | None:
    """Process id of the app in the foreground window (for a UWP frame, the app inside it, see
    ``allowlist.window_pid``), or None when there is no foreground window or its app cannot be told.

    https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getforegroundwindow"""
    from updraft_host.input import allowlist  # a leaf module; imported here to keep this one light

    hwnd = _lib().GetForegroundWindow()
    if not hwnd:
        return None
    return allowlist.window_pid(int(hwnd))


GA_ROOT = 2


def _root_window_at(x: int, y: int) -> int | None:
    user32 = _lib()
    hit = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    if not hit:
        return None
    return int(user32.GetAncestor(hit, GA_ROOT) or hit)


def window_at_point(x: int, y: int) -> int | None:
    """Owner process id of the top-level window a pointer event at screen point (x, y) would land on, or
    None when no window is there. Physical pixels (the host is per-monitor DPI aware). Click-through windows
    (WS_EX_TRANSPARENT) are skipped by the OS, so they are never reported. Raises OverlayError if the window
    disappears while it is being read (the caller must treat that as unreadable, not as "not ours").

    For a UWP frame the answer is the app inside it; if that cannot be told, OverlayError as well.

    https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-windowfrompoint and GetAncestor."""
    from updraft_host.input import allowlist

    root = _root_window_at(x, y)
    if root is None:
        return None
    pid = allowlist.window_pid(root)
    if pid is None:
        raise OverlayError("the window under the point went away, or which app it shows cannot be told")
    return pid


MONITOR_DEFAULTTONULL = 0
LWA_COLORKEY = 0x1
LWA_ALPHA = 0x2
MIN_VISIBLE_ALPHA = 200  # a layered window fainter than this is treated as not there
NULLREGION = 1
GW_HWNDPREV = 3
DWMWA_CLOAKED = 14

Rect = tuple[int, int, int, int]  # left, top, right, bottom


@functools.cache
def _dwmapi() -> ctypes.WinDLL:
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long  # HRESULT
    return dwmapi


def window_rect(hwnd: int) -> Rect:
    """(left, top, right, bottom) of one of OUR windows in physical screen pixels.

    https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getwindowrect"""
    user32 = _lib()
    rect = wintypes.RECT()
    if not user32.GetWindowRect(_check_hwnd(user32, hwnd), ctypes.byref(rect)):
        raise OverlayError(f"GetWindowRect failed (error {ctypes.get_last_error()})")
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _inside_one_monitor(user32: ctypes.WinDLL, area: Rect) -> bool:
    rect = wintypes.RECT(*area)
    monitor = user32.MonitorFromRect(ctypes.byref(rect), MONITOR_DEFAULTTONULL)
    if not monitor:
        return False
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return False
    m = info.rcMonitor
    return bool(m.left <= area[0] and m.top <= area[1] and area[2] <= m.right and area[3] <= m.bottom)


def covers_message(hwnd: int) -> str:
    """The problem text ``window_reachable`` gives when window ``hwnd`` sits above the Stop button. The shell
    uses it to tell the companion cursor's own click-through window from a real covering window."""
    return f"window {int(hwnd):#x} covers the Stop button"


def _covering_windows(user32: ctypes.WinDLL, hwnd: int, area: Rect) -> list[str]:
    """Visible windows ABOVE ``hwnd`` in z-order whose rectangle overlaps ``area``, whether or not they let
    clicks through: a click-through window over Stop still hides it from the user. Cloaked windows (other
    virtual desktops, suspended UWP shells) are not on screen and are skipped; so are windows faint enough
    to be effectively not there."""
    found: list[str] = []
    above = user32.GetWindow(wintypes.HWND(hwnd), GW_HWNDPREV)
    guard = 0
    while above and guard < 4096:  # the chain is finite; the bound only stops a corrupted one
        guard += 1
        if user32.IsWindowVisible(above):
            rect = wintypes.RECT()
            if user32.GetWindowRect(above, ctypes.byref(rect)) and not (
                rect.right <= area[0] or rect.left >= area[2] or rect.bottom <= area[1] or rect.top >= area[3]
            ):
                cloaked = wintypes.DWORD(0)
                _dwmapi().DwmGetWindowAttribute(above, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
                if not cloaked.value and not _is_faint(user32, above):
                    found.append(covers_message(above))
        above = user32.GetWindow(above, GW_HWNDPREV)
    return found


def _is_faint(user32: ctypes.WinDLL, handle: int) -> bool:
    if not user32.GetWindowLongPtrW(handle, GWL_EXSTYLE) & WS_EX_LAYERED:
        return False
    alpha, flags = ctypes.c_ubyte(255), wintypes.DWORD(0)
    ok = user32.GetLayeredWindowAttributes(handle, None, ctypes.byref(alpha), ctypes.byref(flags))
    return bool(ok and flags.value & LWA_ALPHA and alpha.value < 32)


def window_reachable(hwnd: int, stop_rect: Rect) -> list[str]:
    """Why a user could NOT click the Stop button of our window ``hwnd``; empty list = they can. ``stop_rect``
    is the button's rectangle in physical screen pixels. A window that Windows calls visible can still be
    minimised, disabled, empty, clipped to nothing, nearly transparent, colour-keyed, pushed so the button is
    off every monitor, or covered (by something that takes clicks or by something that lets them through).
    The last check asks the OS what is actually under the button's centre (INV-3)."""
    user32 = _lib()
    handle = _check_hwnd(user32, hwnd)
    problems: list[str] = []
    if not user32.IsWindowVisible(handle):
        problems.append("not visible")
    if user32.IsIconic(handle):
        problems.append("minimised")
    if not user32.IsWindowEnabled(handle):
        problems.append("disabled")
    rect = wintypes.RECT()
    if (
        not user32.GetWindowRect(handle, ctypes.byref(rect))
        or rect.right <= rect.left
        or rect.bottom <= rect.top
    ):
        problems.append("empty rectangle")
    if stop_rect[2] <= stop_rect[0] or stop_rect[3] <= stop_rect[1]:
        problems.append("the Stop button has no size")
    elif not _inside_one_monitor(user32, stop_rect):
        problems.append("the Stop button is not fully on a monitor")
    gdi32 = _gdi32()
    region = gdi32.CreateRectRgn(0, 0, 0, 0)
    try:
        if region and user32.GetWindowRgn(handle, region) == NULLREGION:
            problems.append("clipped to an empty region")
    finally:
        if region:
            gdi32.DeleteObject(region)
    if user32.GetWindowLongPtrW(handle, GWL_EXSTYLE) & WS_EX_LAYERED:
        alpha, flags = ctypes.c_ubyte(255), wintypes.DWORD(0)
        if user32.GetLayeredWindowAttributes(handle, None, ctypes.byref(alpha), ctypes.byref(flags)):
            if flags.value & LWA_COLORKEY:
                problems.append("a colour key makes part of the window see-through")
            if flags.value & LWA_ALPHA and alpha.value < MIN_VISIBLE_ALPHA:
                problems.append(f"nearly transparent (alpha {alpha.value})")
    problems += _covering_windows(user32, int(hwnd), stop_rect)
    centre = ((stop_rect[0] + stop_rect[2]) // 2, (stop_rect[1] + stop_rect[3]) // 2)
    if _root_window_at(*centre) != int(hwnd):
        problems.append("another window is at the Stop button")
    return problems


def cursor_position() -> tuple[int, int]:
    """Where the pointer is right now, in physical screen pixels.

    https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getcursorpos"""
    user32 = _lib()
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise OverlayError(f"GetCursorPos failed (error {ctypes.get_last_error()})")
    return int(point.x), int(point.y)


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
