"""A system-wide hotkey that reports both the press and the release, for tap-to-type and hold-to-talk.

``RegisterHotKey`` only says when the combination goes down, so the release is found by polling the keys. A
dedicated thread owns the registration, because hotkey messages are delivered to the registering thread.
https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-registerhotkey
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Signal

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012


@dataclass(frozen=True)
class Combo:
    name: str
    modifiers: int
    key: int
    watch: tuple[int, ...]  # every virtual key that must be up before the press counts as over


CHOICES = (
    Combo("Ctrl+Alt+U", MOD_CONTROL | MOD_ALT, 0x55, (0x11, 0x12, 0x55)),
    Combo("Ctrl+Alt+J", MOD_CONTROL | MOD_ALT, 0x4A, (0x11, 0x12, 0x4A)),
    Combo("Ctrl+Shift+F9", MOD_CONTROL | MOD_SHIFT, 0x78, (0x11, 0x10, 0x78)),
)


def _user32() -> Any:
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    u.RegisterHotKey.restype = wintypes.BOOL
    u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
    ]  # fmt: skip
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u.GetAsyncKeyState.restype = ctypes.c_short
    return u


class Hotkey(QObject):
    pressed = Signal()
    released = Signal(float)  # how many seconds it was held

    def __init__(self, choices: tuple[Combo, ...] = CHOICES) -> None:
        super().__init__()
        self._choices = choices
        self.name = ""  # the combination that was registered, or "" if none could be
        self._ready = threading.Event()
        self._closing = False
        self._thread_id = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(3)

    def _run(self) -> None:
        user32 = _user32()
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._thread_id = int(kernel32.GetCurrentThreadId())
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # makes this thread's message queue exist
        combo = next(
            (c for c in self._choices if user32.RegisterHotKey(None, 1, c.modifiers | MOD_NOREPEAT, c.key)),
            None,
        )
        if combo is None:
            self._ready.set()
            return
        self.name = combo.name
        self._ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message != WM_HOTKEY or self._closing:
                    continue
                started = time.monotonic()
                self.pressed.emit()
                main_up: float | None = None
                while not self._closing:
                    time.sleep(0.02)
                    down = [bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in combo.watch]
                    if main_up is None and not down[-1]:
                        main_up = time.monotonic()
                    # Wait for Ctrl and Alt too: a task that starts while they are still down would see them.
                    if not any(down):
                        break
                self.released.emit((main_up or time.monotonic()) - started)
        finally:
            user32.UnregisterHotKey(None, 1)

    def close(self) -> None:
        self._closing = True
        if self._thread_id and self._thread.is_alive():
            _user32().PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(1)
