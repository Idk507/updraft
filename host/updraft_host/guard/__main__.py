"""The guard process. Started by the host; talks to it over stdin/stdout, one word per line.

    host -> guard:  arm | disarm | quit          (end of input counts as quit)
    guard -> host:  ready | armed | disarmed | paused <reason> | error <text>

It creates ``Local\\UpdraftPause`` as a manual-reset event that starts SET (paused). Only ``arm`` clears it.
If the host goes away, the event is set before the guard exits.

Windows notes for the reader: a "low-level hook" is a callback Windows runs for every keyboard or mouse event
in the session, before any app sees it. It only fires while this thread pumps messages, hence ``GetMessageW``.
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
from ctypes import wintypes

from updraft_host.guard.logic import GuardLogic, hooks_missed_input

EVENT_NAME = "Local\\UpdraftPause"
ERROR_ALREADY_EXISTS = 183
WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_SYSKEYDOWN, WM_MOUSEMOVE, WM_QUIT = 0x0100, 0x0104, 0x0200, 0x0012
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = (("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD))


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


def main() -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetTickCount.restype = wintypes.DWORD
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
    ]  # fmt: skip
    user32.SetProcessDpiAwarenessContext.argtypes = [wintypes.HANDLE]
    user32.SetProcessDpiAwarenessContext(wintypes.HANDLE(-4))  # hook coordinates in real pixels

    out: queue.Queue[str | None] = queue.Queue()

    def writer() -> None:  # printing happens off the hook thread, so a slow pipe can never delay a hook
        while (line := out.get()) is not None:
            try:
                print(line, flush=True)
            except OSError:
                return

    writer_thread = threading.Thread(target=writer, daemon=True)
    writer_thread.start()

    event = kernel32.CreateEventW(None, True, True, EVENT_NAME)
    if not event or ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        # Somebody else owns the name: another Updraft, or a squatter that would never set it.
        out.put("error the pause event already exists: is another Updraft running?")
        out.put(None)
        writer_thread.join(1)
        return 2

    logic = GuardLogic()
    lock = threading.Lock()
    seen = [int(kernel32.GetTickCount())]  # when a hook callback last ran

    def pause(reason: str) -> None:
        kernel32.SetEvent(event)  # first: this is the line that stops the agent
        out.put(f"paused {reason}")

    def on_keyboard(code: int, wparam: int, lparam: int) -> int:
        if code >= 0:
            info = KBDLLHOOKSTRUCT.from_address(lparam)
            seen[0] = int(kernel32.GetTickCount())
            with lock:
                reason = logic.on_key(
                    info.vkCode,
                    wparam in (WM_KEYDOWN, WM_SYSKEYDOWN),
                    bool(info.flags & LLKHF_INJECTED),
                    info.dwExtraInfo,
                    time.monotonic(),
                )
                if reason:
                    pause(reason)
        return int(user32.CallNextHookEx(None, code, wparam, lparam))

    def on_mouse(code: int, wparam: int, lparam: int) -> int:
        if code >= 0:
            info = MSLLHOOKSTRUCT.from_address(lparam)
            seen[0] = int(kernel32.GetTickCount())
            with lock:
                reason = logic.on_mouse(
                    wparam == WM_MOUSEMOVE,
                    info.pt.x,
                    info.pt.y,
                    bool(info.flags & LLMHF_INJECTED),
                    info.dwExtraInfo,
                )
                if reason:
                    pause(reason)
        return int(user32.CallNextHookEx(None, code, wparam, lparam))

    keyboard, mouse = HOOKPROC(on_keyboard), HOOKPROC(on_mouse)  # kept alive for as long as the hooks are
    module = kernel32.GetModuleHandleW(None)
    hooks = [
        user32.SetWindowsHookExW(WH_KEYBOARD_LL, keyboard, module, 0),
        user32.SetWindowsHookExW(WH_MOUSE_LL, mouse, module, 0),
    ]
    if not all(hooks):
        out.put(f"error could not install the input hooks (error {ctypes.get_last_error()})")
        out.put(None)
        writer_thread.join(1)
        return 3

    main_thread = kernel32.GetCurrentThreadId()

    def watch_the_hooks() -> None:
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        while True:
            time.sleep(0.2)
            with lock:
                if not logic.armed or not user32.GetLastInputInfo(ctypes.byref(info)):
                    continue
                if hooks_missed_input(int(info.dwTime), seen[0]):
                    logic.disarm()
                    pause("hook_lost")

    threading.Thread(target=watch_the_hooks, daemon=True).start()

    def commands() -> None:
        for raw in sys.stdin:
            word = raw.strip()
            with lock:
                if word == "arm" and not logic.may_arm(time.monotonic()):
                    out.put(
                        "paused esc_esc"
                    )  # the user just stopped everything: a late command must not undo it
                elif word == "arm":
                    seen[0] = int(kernel32.GetTickCount())
                    logic.arm()
                    kernel32.ResetEvent(event)
                    out.put("armed")
                elif word == "disarm":
                    logic.disarm()
                    out.put("disarmed")
                elif word == "quit":
                    break
        kernel32.SetEvent(event)
        user32.PostThreadMessageW(main_thread, WM_QUIT, 0, 0)

    message = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # makes this thread's message queue exist
    threading.Thread(target=commands, daemon=True).start()
    out.put("ready")
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        pass

    kernel32.SetEvent(event)
    for hook in hooks:
        user32.UnhookWindowsHookEx(hook)
    out.put(None)
    writer_thread.join(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
