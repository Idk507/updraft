"""How long the user's hands have been off the mouse and keyboard."""

from __future__ import annotations

import ctypes
from ctypes import wintypes


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_ms() -> int:
    """Milliseconds since the last real or injected input. 10 minutes if Windows will not say."""
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 600_000
    return int((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF)
