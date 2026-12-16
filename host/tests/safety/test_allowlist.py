"""Which windows Updraft may act in (ADR 0006)."""

import pytest
from updraft_host.input.allowlist import DEFAULT_APPS, NEVER, TargetWindow, allowed


def window(process: str, title: str = "Untitled") -> TargetWindow:
    return TargetWindow(hwnd=1, pid=2, title=title, process=process)


def test_notepad_is_allowed_by_default() -> None:
    assert allowed(window("Notepad.exe"), DEFAULT_APPS)


def test_the_fixture_is_allowed_by_its_title() -> None:
    assert allowed(window("python.exe", "Updraft Fixture"), DEFAULT_APPS)


@pytest.mark.parametrize("title", ["", "Python 3.12", "Updraft Fixture - evil"])
def test_any_other_python_window_is_refused(title: str) -> None:
    assert not allowed(window("python.exe", title), DEFAULT_APPS)


@pytest.mark.parametrize("process", sorted(NEVER))
def test_inv4_blocked_apps_stay_blocked_even_if_named_on_the_command_line(process: str) -> None:
    assert not allowed(window(process), (process,))


def test_inv4_an_unreadable_process_is_refused() -> None:
    assert not allowed(window(""), ("", "notepad.exe"))


def test_an_empty_allowlist_allows_nothing() -> None:
    assert not allowed(window("notepad.exe"), ())
