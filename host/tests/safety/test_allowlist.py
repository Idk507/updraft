"""Which windows Updraft may act in (ADR 0006)."""

import pytest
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
    assert not is_opened_window(settings, "settings", 1, anything)  # denylisted
