"""Which windows Updraft may act in (ADR 0006)."""

import sys

import pytest
from updraft_host.input import allowlist
from updraft_host.input.allowlist import DEFAULT_APPS, NEVER, TargetWindow, allowed, is_opened_window


def window(process: str, title: str = "Untitled") -> TargetWindow:
    return TargetWindow(hwnd=1, pid=2, title=title, process=process)


NARROW = ("fixture", "notepad.exe")  # what --allow can still narrow it to


def test_notepad_is_allowed_by_default() -> None:
    assert allowed(window("Notepad.exe"), DEFAULT_APPS)


@pytest.mark.parametrize(
    "process", ["chrome.exe", "Code.exe", "explorer.exe", "Docker Desktop.exe", "WhatsApp.exe"]
)
def test_adr0012_ordinary_apps_are_allowed_by_default(process: str) -> None:
    assert allowed(window(process), DEFAULT_APPS)


@pytest.mark.parametrize(
    "process", ["keepass.exe", "regedit.exe", "SystemSettings.exe", "powershell.exe", "Updraft.exe"]
)
def test_adr0012_the_short_denylist_still_applies_by_default(process: str) -> None:
    assert not allowed(window(process), DEFAULT_APPS)


def test_the_fixture_is_allowed_by_its_title() -> None:
    assert allowed(window("python.exe", "Updraft Fixture"), NARROW)


@pytest.mark.parametrize("title", ["", "Python 3.12", "Updraft Fixture - evil"])
def test_any_other_python_window_is_refused(title: str) -> None:
    assert not allowed(window("python.exe", title), NARROW)


def test_a_narrow_list_still_refuses_everything_else() -> None:
    assert not allowed(window("chrome.exe"), NARROW)


@pytest.mark.parametrize("process", sorted(NEVER))
def test_inv4_blocked_apps_stay_blocked_even_if_named_on_the_command_line(process: str) -> None:
    assert not allowed(window(process), (process,))


def test_inv4_an_unreadable_process_is_refused() -> None:
    assert not allowed(window(""), ("", "notepad.exe"))


def test_an_empty_allowlist_allows_nothing() -> None:
    assert not allowed(window("notepad.exe"), ())


def test_inv8_after_opening_an_app_only_its_own_allowed_window_is_taken() -> None:
    notepad = TargetWindow(2, 20, "Untitled - Notepad", "Notepad.exe")
    other = TargetWindow(1, 10, "Inbox", "chrome.exe")
    settings = TargetWindow(3, 30, "Settings", "SystemSettings.exe")
    anything = ("*",)
    assert is_opened_window(notepad, "notepad", 1, anything)
    assert is_opened_window(notepad, "notepad", 2, anything)  # it was already in front
    assert not is_opened_window(other, "notepad", 1, anything)  # not up yet
    assert not is_opened_window(other, "calculator", 1, anything)  # nothing changed
    assert is_opened_window(other, "calculator", 2, anything)
    docker = TargetWindow(1, 10, "Docker", "Docker Desktop.exe")
    assert is_opened_window(docker, "docker desktop", 1, anything)  # it was already in front
    assert not is_opened_window(settings, "settings", 1, anything)  # denylisted


# ---- UWP apps live inside a frame window owned by ApplicationFrameHost.exe ---------------------------------
# Seen live: Calculator's top-level window belongs to ApplicationFrameHost.exe; the app itself owns the child
# window of class Windows.UI.Core.CoreWindow. The app inside the frame is what the checks must judge.

FRAME_HOST = 500
NAMES = {
    FRAME_HOST: "ApplicationFrameHost.exe", 600: "SystemSettings.exe", 700: "CalculatorApp.exe",
    800: "Notepad.exe", 900: "Photos.exe",
}  # fmt: skip


class FakeDesktop:
    """Top-level windows and their CoreWindow children, as the Win32 lookups would report them."""

    def __init__(self) -> None:
        self.owner = {10: FRAME_HOST, 20: FRAME_HOST, 30: 800, 40: FRAME_HOST, 50: FRAME_HOST, 60: FRAME_HOST}
        self.cores = {10: [11], 20: [21], 40: [], 50: [51, 52], 60: [61], 30: []}
        self.owner |= {11: 600, 21: 700, 51: 700, 52: 900, 61: FRAME_HOST}
        self.front = 10
        self.looked: list[int] = []

    def cores_of(self, hwnd: int) -> list[int]:
        self.looked.append(hwnd)
        return self.cores.get(hwnd, [])


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> FakeDesktop:
    fake = FakeDesktop()
    monkeypatch.setattr(allowlist, "_owner_pid", fake.owner.get)
    monkeypatch.setattr(allowlist, "process_name", lambda pid: NAMES.get(pid, ""))
    monkeypatch.setattr(allowlist, "_core_windows", fake.cores_of)
    monkeypatch.setattr(allowlist, "_foreground_hwnd", lambda: fake.front)
    monkeypatch.setattr(allowlist, "window_title", lambda hwnd: "Title")
    return fake


@pytest.mark.safety
def test_inv4_settings_inside_a_uwp_frame_is_refused_even_when_any_app_is_allowed(desk: FakeDesktop) -> None:
    front = allowlist.foreground_window()
    assert front is not None and front.process == "SystemSettings.exe" and front.pid == 600
    assert not allowed(front, DEFAULT_APPS)
    assert allowlist.window_pid(10) == 600


@pytest.mark.safety
def test_inv4_calculator_inside_its_frame_is_still_allowed(desk: FakeDesktop) -> None:
    desk.front = 20
    front = allowlist.foreground_window()
    assert front == TargetWindow(20, 700, "Title", "CalculatorApp.exe")
    assert allowed(front, DEFAULT_APPS)


@pytest.mark.safety
def test_inv4_two_uwp_apps_are_not_the_same_app(desk: FakeDesktop) -> None:
    assert allowlist.window_pid(10) != allowlist.window_pid(20)


@pytest.mark.safety
@pytest.mark.parametrize(
    "hwnd", [40, 50, 60], ids=["no app inside", "two apps inside", "only the frame host inside"]
)
def test_inv4_a_frame_whose_app_cannot_be_told_is_refused(desk: FakeDesktop, hwnd: int) -> None:
    desk.front = hwnd
    assert allowlist.window_pid(hwnd) is None
    front = allowlist.foreground_window()
    assert front is not None and front.process == ""
    assert not allowed(front, DEFAULT_APPS)


@pytest.mark.safety
def test_inv4_an_ordinary_window_is_judged_by_its_own_process(desk: FakeDesktop) -> None:
    desk.front = 30
    assert allowlist.foreground_window() == TargetWindow(30, 800, "Title", "Notepad.exe")
    assert allowlist.window_pid(30) == 800 and 30 not in desk.looked


@pytest.mark.safety
def test_inv4_a_gone_window_has_no_app(desk: FakeDesktop) -> None:
    desk.front = 99
    assert allowlist.window_pid(99) is None and allowlist.foreground_window() is None


@pytest.mark.safety
def test_inv4_the_frame_host_itself_is_never_allowed() -> None:
    assert not allowed(window("ApplicationFrameHost.exe"), ("*", "applicationframehost.exe"))


@pytest.mark.safety
def test_inv4_the_input_gate_sees_the_app_inside_the_frame(
    desk: FakeDesktop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from updraft_host.overlay import winapi

    monkeypatch.setattr(winapi, "_lib", lambda: SimpleNamespace(GetForegroundWindow=lambda: desk.front))
    monkeypatch.setattr(winapi, "_root_window_at", lambda x, y: {1: 10, 2: 20, 4: 40}.get(x))
    assert winapi.foreground_window_pid() == 600
    desk.front = 40
    assert winapi.foreground_window_pid() is None  # the gate refuses keys: "no foreground window"
    assert winapi.window_at_point(1, 0) == 600 and winapi.window_at_point(2, 0) == 700
    assert winapi.window_at_point(3, 0) is None
    with pytest.raises(winapi.OverlayError):
        winapi.window_at_point(4, 0)  # the gate refuses the click as unreadable


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")
def test_the_win32_lookups_answer_for_a_window_that_does_not_exist() -> None:
    assert allowlist.window_pid(0x7FFFFFF0) is None
    assert allowlist._core_windows(0x7FFFFFF0) == []


def test_inv4_windows_security_is_never_allowed() -> None:
    assert "sechealthui.exe" in allowlist.NEVER and "systemsettings.exe" in allowlist.NEVER


@pytest.mark.safety
@pytest.mark.parametrize(
    "name",
    [
        "powershell_ise", "python", "pythonw", "wsl", "bash", "ubuntu", "openconsole", "git-bash",
        "alacritty", "wezterm-gui", "conemu", "conemu64", "node", "mshta", "rundll32", "wscript", "cscript",
        "regedt32", "msconfig", "perfmon", "systempropertiesadvanced", "credentialuibroker", "enpass",
        "nordpass", "keeper",
    ],
)  # fmt: skip
def test_inv4_more_shells_interpreters_and_secret_stores_are_never_allowed(name: str) -> None:
    assert not allowed(window(f"{name}.exe"), DEFAULT_APPS)
    assert not allowed(window(f"{name}.exe"), (f"{name}.exe", "fixture"))


@pytest.mark.parametrize("apps", [DEFAULT_APPS, NARROW])
@pytest.mark.parametrize("process", ["python.exe", "pythonw.exe"])
def test_the_fixture_still_works_although_python_is_blocked(apps: tuple[str, ...], process: str) -> None:
    assert allowed(window(process, "Updraft Fixture"), apps)
    assert not allowed(window(process, "Updraft Fixture "), apps)
    assert not allowed(window(process, "Python"), apps)


def test_the_fixture_title_does_not_let_another_blocked_app_through() -> None:
    assert not allowed(window("cmd.exe", "Updraft Fixture"), DEFAULT_APPS)


@pytest.mark.parametrize("process", ["notepad.exe", "explorer.exe", "Code.exe", "pythonista.exe"])
def test_apps_near_the_new_names_are_still_allowed(process: str) -> None:
    assert allowed(window(process), DEFAULT_APPS)


@pytest.mark.parametrize("process", ["python3.13.exe", "pythonw3.12.exe", "ubuntu2204.exe", "py.exe"])
def test_inv4_versioned_interpreters_are_never_allowed(process: str) -> None:
    window = TargetWindow(hwnd=1, pid=2, title="Prompt", process=process)
    assert not allowed(window, {"*", process})


def _track(monkeypatch: pytest.MonkeyPatch, window_class: str, process: str) -> object:
    """``Controller.track`` with ``window_class`` in front of an already chosen target; returns the target."""
    from types import SimpleNamespace

    from updraft_host.__main__ import Controller

    before = TargetWindow(1, 10, "Untitled - Notepad", "notepad.exe")
    front = TargetWindow(2, 20, "", process)
    monkeypatch.setattr(allowlist, "foreground_window", lambda: front)
    monkeypatch.setattr(allowlist, "window_class", lambda hwnd: window_class, raising=False)
    host = SimpleNamespace(running=False, apps=DEFAULT_APPS, target=before)
    Controller.track(host)  # type: ignore[arg-type]
    return "kept" if host.target == before else host.target.process


@pytest.mark.parametrize(
    "window_class",
    [
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "Progman",
        "WorkerW",
        "TaskListThumbnailWnd",
        "XamlExplorerHostIslandWindow",
        "MultitaskingViewFrame",
    ],
)
def test_the_taskbar_tray_and_desktop_do_not_replace_the_target_app(
    monkeypatch: pytest.MonkeyPatch, window_class: str
) -> None:
    assert _track(monkeypatch, window_class, "Explorer.EXE") == "kept"


@pytest.mark.parametrize(
    ("window_class", "process"), [("CabinetWClass", "explorer.exe"), ("WorkerW", "other.exe")]
)
def test_a_folder_window_or_another_app_still_becomes_the_target(
    monkeypatch: pytest.MonkeyPatch, window_class: str, process: str
) -> None:
    monkeypatch.setattr(allowlist, "_locations", lambda hwnd: ["C:\\Windows"])  # an ordinary folder
    assert _track(monkeypatch, window_class, process) == process
