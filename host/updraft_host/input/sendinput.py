"""Thin ctypes wrapper over ``SendInput``. Decides nothing. Only ``executor.py`` may call ``send``.

Windows notes for the reader: ``SendInput`` takes an array of INPUT structs (mouse or key events)
and injects them as one uninterrupted sequence. Absolute mouse coordinates are not pixels: they run
0..65535 across the whole virtual desktop (all monitors), hence ``_absolute``.
https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-sendinput
"""

from __future__ import annotations

import ctypes
import functools
from collections.abc import Sequence
from ctypes import wintypes

from updraft_host.input.tag import AGENT_TAG

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOVE, LEFTDOWN, LEFTUP, WHEEL, VIRTUALDESK, ABSOLUTE = 0x0001, 0x0002, 0x0004, 0x0800, 0x4000, 0x8000
RIGHTDOWN, RIGHTUP = 0x0008, 0x0010
KEY_EXTENDED, KEY_UP, KEY_UNICODE = 0x0001, 0x0002, 0x0004
WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _UNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT))


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", wintypes.DWORD), ("u", _UNION))


@functools.cache
def _user32() -> ctypes.WinDLL:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    return user32


def virtual_desktop() -> tuple[int, int, int, int]:
    metric = _user32().GetSystemMetrics
    return metric(76), metric(77), metric(78), metric(79)  # SM_X/Y/CX/CYVIRTUALSCREEN


def _absolute(x: int, y: int, desktop: tuple[int, int, int, int]) -> tuple[int, int]:
    left, top, width, height = desktop
    # +0.5 pixel: Windows maps back with a floor, so aim at the middle of the pixel.
    return int((x - left + 0.5) * 65536 / width), int((y - top + 0.5) * 65536 / height)


def mouse(flags: int, x: int, y: int, desktop: tuple[int, int, int, int], data: int = 0) -> INPUT:
    ax, ay = _absolute(x, y, desktop)
    event = INPUT(type=INPUT_MOUSE)
    event.mi = MOUSEINPUT(ax, ay, data & 0xFFFFFFFF, flags | MOVE | ABSOLUTE | VIRTUALDESK, 0, AGENT_TAG)
    return event


def release(flags: int) -> INPUT:
    """A button-up where the pointer is now, without moving it."""
    event = INPUT(type=INPUT_MOUSE)
    event.mi = MOUSEINPUT(0, 0, 0, flags, 0, AGENT_TAG)
    return event


def key(vk: int, *, up: bool = False, extended: bool = False) -> INPUT:
    event = INPUT(type=INPUT_KEYBOARD)
    flags = (KEY_UP if up else 0) | (KEY_EXTENDED if extended else 0)
    event.ki = KEYBDINPUT(vk, 0, flags, 0, AGENT_TAG)
    return event


def unicode_char(code_unit: int, *, up: bool = False) -> INPUT:
    event = INPUT(type=INPUT_KEYBOARD)
    event.ki = KEYBDINPUT(0, code_unit, KEY_UNICODE | (KEY_UP if up else 0), 0, AGENT_TAG)
    return event


def send(events: Sequence[INPUT]) -> None:
    array = (INPUT * len(events))(*events)
    sent = _user32().SendInput(len(events), array, ctypes.sizeof(INPUT))
    if sent != len(events):
        raise OSError(ctypes.get_last_error(), f"SendInput injected {sent} of {len(events)} events")
