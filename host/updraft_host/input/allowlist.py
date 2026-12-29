"""Which app Updraft may act in (ADR 0006). Read-only Win32 lookups plus a pure matching rule."""

from __future__ import annotations

import ctypes
import functools
import queue
import re
import threading
import time
from collections.abc import Collection
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import PureWindowsPath

from updraft_protocol.rules import PAGE_FOLDER

FIXTURE = "fixture"
FIXTURE_TITLE = "Updraft Fixture"
DEFAULT_APPS = ("*",)  # any app that is not on the list below (ADR 0012); --allow narrows it again

# Never allowed, whatever the command line says. Updraft itself; password managers; Windows' own admin tools;
# terminals, shells and interpreters, because typing into one would bypass the review of terminal commands.
NEVER = frozenset(
    {
        "updraft.exe", "updraftworker.exe", "claude.exe",
        "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "lastpass.exe", "dashlane.exe",
        "systemsettings.exe", "sechealthui.exe", "control.exe", "regedit.exe", "mmc.exe", "taskmgr.exe",
        "applicationframehost.exe",  # a UWP frame is named by the app inside it; this name never gets through
        "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe", "mintty.exe",
        "powershell_ise.exe", "python.exe", "pythonw.exe", "wsl.exe", "bash.exe", "ubuntu.exe",
        "openconsole.exe", "git-bash.exe", "alacritty.exe", "wezterm-gui.exe", "conemu.exe", "conemu64.exe",
        "node.exe", "mshta.exe", "rundll32.exe", "wscript.exe", "cscript.exe", "regedt32.exe",
        "msconfig.exe", "perfmon.exe", "systempropertiesadvanced.exe", "credentialuibroker.exe",
        "enpass.exe", "nordpass.exe", "keeper.exe",
    }
)  # fmt: skip


# explorer.exe also draws the taskbar, the tray pop-ups, the desktop and the task switcher. One of these
# coming to the front is not a switch to another app. Folder windows (CabinetWClass) are not listed.
SHELL_CLASSES = frozenset(
    {
        "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland", "TaskListThumbnailWnd", "Progman", "WorkerW",
        "XamlExplorerHostIslandWindow", "MultitaskingViewFrame",
    }
)  # fmt: skip


@dataclass(frozen=True)
class TargetWindow:
    hwnd: int
    pid: int
    title: str
    process: str


# The process behind an app name the planner can open, where we know it.
PROCESS_OF = {"notepad": "notepad.exe", "paint": "mspaint.exe", "vscode": "code.exe", "chrome": "chrome.exe"}


# Programs not named after the app, accepted when their window was already in front.
ALSO_KNOWN = {
    "whatsapp": {"whatsapp.root.exe"}, "word": {"winword.exe"}, "microsoft word": {"winword.exe"},
    "edge": {"msedge.exe"}, "microsoft edge": {"msedge.exe"}, "excel": {"excel.exe"},
}  # fmt: skip


def is_opened_window(window: TargetWindow, app: str, before: int, apps: Collection[str]) -> bool:
    """Whether the window now in front is the one ``open_app`` was waiting for, and one we may act in. A known
    app must be its own process; for any other, the window in front must have changed, or already be that of a
    program with exactly this name (Docker Desktop.exe)."""
    if not allowed(window, apps):
        return False
    want = PROCESS_OF.get(app.lower())
    if want:
        return window.process.lower() == want
    return window.hwnd != before or window.process.lower() in {
        f"{app.lower()}.exe",
        *ALSO_KNOWN.get(app.lower(), ()),
    }


# the same interpreters and Linux shells under their versioned names
_VERSIONED = re.compile(r"(pythonw?\d[\d.]*w?|ubuntu\d+|py|pyw)\.exe")


# Explorer also shows Control Panel. Its pages have many ids, so the other way round: of the places that are
# not on a disk ("::{id}"), only these may be worked in.
_PLACE_IDS = frozenset(
    {
        "20d04fe0-3aea-1069-a2d8-08002b30309d",  # This PC
        "645ff040-5081-101b-9f08-00aa002f954e",  # Recycle Bin
        "f874310e-b6b7-47dc-bc84-b9e6b38f5903",  # Home
        "679f85cb-0220-4080-b29b-5540cc05aab6",  # Quick access
        "e88865ea-0e1c-4e20-9aa6-edcd0212c87c",  # Gallery
        "f02c1a0d-be21-4350-88b0-7367fc96ef3c",  # Network
        "031e4825-7b94-4dc3-b131-e946b44c8dd5",  # Libraries
        "018d5c66-4533-4307-9b53-224de2ed1fe6",  # OneDrive
        "9343812e-1c37-4a49-a12e-4b2d810d956b",  # search results
    }
)
_PLACE = re.compile(r"::\{([^}]*)\}?")
# (hwnd, title) -> (when it was asked, off limits). Kept briefly: this is asked many times a second.
_seen_folders: dict[tuple[int, str], tuple[float, bool]] = {}
_KEPT_S = 0.25
_ASK_S = 0.5


def _read_locations(hwnd: int) -> list[str]:
    from comtypes.client import CreateObject

    windows = CreateObject("Shell.Application", dynamic=True).Windows()
    found = []
    for index in range(windows.Count):
        try:
            item = windows.Item(index)
            theirs = item is None or int(item.HWND) != hwnd
        except Exception:  # noqa: S112 - a window that is closing: not the one asked about
            continue
        if not theirs:  # one per tab
            found.append(str(item.Document.Folder.Self.Path))
    return found


class _ShellAsker:
    """Asks Explorer on its own thread. A hung Explorer costs one short wait, not one for every question, so
    Stop stays usable (INV-3). The thread is a daemon: a call that never returns does not block exit."""

    def __init__(self) -> None:
        self._questions: queue.Queue[tuple[int, queue.Queue[list[str] | None]]] = queue.Queue()
        self._busy = threading.Lock()  # held from asking until Explorer has answered
        threading.Thread(target=self._serve, name="updraft-shell", daemon=True).start()

    def _serve(self) -> None:
        import comtypes

        comtypes.CoInitialize()  # type: ignore[no-untyped-call]
        while True:
            hwnd, answer = self._questions.get()
            try:
                answer.put(_read_locations(hwnd))
            except Exception:  # COM errors come in many types; all of them mean "not known"
                answer.put(None)
            finally:
                self._busy.release()

    def ask(self, hwnd: int) -> list[str] | None:
        if not self._busy.acquire(blocking=False):
            return None
        answer: queue.Queue[list[str] | None] = queue.Queue(1)
        self._questions.put((hwnd, answer))
        try:
            return answer.get(timeout=_ASK_S)
        except queue.Empty:
            return None


@functools.cache
def _asker() -> _ShellAsker:
    return _ShellAsker()


def _locations(hwnd: int) -> list[str] | None:
    """What each tab of the folder window ``hwnd`` shows, or None if Explorer did not say."""
    return _asker().ask(hwnd)


def is_control_panel(window: TargetWindow) -> bool:
    """A folder window that shows Control Panel or another of Windows' own pages, or that cannot be told
    apart from one."""
    if window_class(window.hwnd) != "CabinetWClass":
        return False
    key = (window.hwnd, window.title)
    asked, panel = _seen_folders.get(key, (float("-inf"), False))
    if time.monotonic() - asked > _KEPT_S:
        found = _locations(window.hwnd)
        if not found:
            return True  # not remembered: a window that has just opened may answer the next time
        if len(_seen_folders) > 200:
            _seen_folders.clear()
        panel = any(
            PAGE_FOLDER.search(place) or any(x.lower() not in _PLACE_IDS for x in _PLACE.findall(place))
            for place in found
        )
        _seen_folders[key] = (time.monotonic(), panel)
    return panel


def allowed(window: TargetWindow, apps: Collection[str]) -> bool:
    process = window.process.lower()
    if not process:
        return False
    entries = {a.lower() for a in apps}
    # The fixture app runs as python.exe, which is otherwise on the list above, so it is looked at first.
    if process in {"python.exe", "pythonw.exe"} and window.title == FIXTURE_TITLE:
        if entries & {FIXTURE, "*"}:
            return True
    if process in NEVER or _VERSIONED.fullmatch(process):
        return False
    if process == "explorer.exe" and is_control_panel(window):
        return False
    return "*" in entries or process in entries


def is_shell_window(window: TargetWindow) -> bool:
    return window.process.lower() == "explorer.exe" and window_class(window.hwnd) in SHELL_CLASSES


@functools.cache
def _libs() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getclassnamew (returns 0 on failure)
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]  # fmt: skip
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-findwindowexw (Windows 2000+; searches
    # direct children only; NULL when there is no further match)
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    return user32, kernel32


def process_name(pid: int) -> str:
    """The exe file name of ``pid``, or "" if it cannot be read (which is never allowed)."""
    _user32, kernel32 = _libs()
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return PureWindowsPath(buffer.value).name
    finally:
        kernel32.CloseHandle(handle)


# UWP apps (Calculator, Settings, Photos...) do not own their top-level window: it is a frame window owned by
# ApplicationFrameHost.exe, one process shared by all of them. The app itself owns a child window of class
# Windows.UI.Core.CoreWindow inside that frame. So the frame's own process says nothing about which app it is.
FRAME_HOST = "applicationframehost.exe"
CORE_WINDOW = "Windows.UI.Core.CoreWindow"


def _owner_pid(hwnd: int) -> int | None:
    """The process that created ``hwnd`` itself, or None if there is no such window any more."""
    user32, _kernel32 = _libs()
    pid = wintypes.DWORD(0)
    if not user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid)):
        return None
    return int(pid.value) or None


def _core_windows(hwnd: int) -> list[int]:
    """The direct children of ``hwnd`` whose class is CoreWindow."""
    user32, _kernel32 = _libs()
    found: list[int] = []
    child = None
    while len(found) < 16:  # a frame holds one; the cap only stops a pathological loop
        child = user32.FindWindowExW(wintypes.HWND(hwnd), child, CORE_WINDOW, None)
        if not child:
            break
        found.append(int(child))
    return found


def window_pid(hwnd: int) -> int | None:
    """The process of the app ``hwnd`` shows: its owner, or for a UWP frame the app inside it. None if the
    window is gone or, for a frame, if exactly one app inside it cannot be found (a minimised or suspended
    UWP app takes its CoreWindow out of the frame). None is never allowed and never matches a target."""
    pid = _owner_pid(hwnd)
    if pid is None or process_name(pid).lower() != FRAME_HOST:
        return pid
    inside = {_owner_pid(core) for core in _core_windows(hwnd)} - {None, pid}
    return inside.pop() if len(inside) == 1 else None


def _foreground_hwnd() -> int:
    user32, _kernel32 = _libs()
    return int(user32.GetForegroundWindow() or 0)


def window_title(hwnd: int) -> str:
    user32, _kernel32 = _libs()
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(wintypes.HWND(hwnd), title, len(title))
    return title.value


def window_class(hwnd: int) -> str:
    """The window class of ``hwnd``, or "" if there is no such window any more."""
    user32, _kernel32 = _libs()
    name = ctypes.create_unicode_buffer(257)  # class names are at most 256 characters
    user32.GetClassNameW(wintypes.HWND(hwnd), name, len(name))
    return name.value


def foreground_window() -> TargetWindow | None:
    """The window in front, named by the app it shows (see ``window_pid``). A UWP frame whose app cannot be
    told comes back with no process name, which ``allowed`` always refuses."""
    hwnd = _foreground_hwnd()
    if not hwnd:
        return None
    owner = _owner_pid(hwnd)
    if owner is None:
        return None
    pid = window_pid(hwnd)
    if pid is None:
        return TargetWindow(hwnd, owner, window_title(hwnd), "")
    return TargetWindow(hwnd, pid, window_title(hwnd), process_name(pid))


def bring_to_front(hwnd: int) -> bool:
    user32, _kernel32 = _libs()
    return bool(user32.SetForegroundWindow(wintypes.HWND(hwnd)))
