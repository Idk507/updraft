"""A task that asks for typing in an app must not be swapped for a file."""

from updraft import planner
from updraft_protocol import UiaSnapshot, WindowInfo


def test_without_the_app_window_the_planner_is_told_not_to_write_a_file_instead() -> None:
    no_app = UiaSnapshot(window=WindowInfo(hwnd=0, title="", process=""), elements=[])
    history = ["Opening Notepad -> ok"]
    system, user = planner.render("In Notepad, type the word hello", history, no_app)
    rules = " ".join(system["content"].split())
    assert "Never do it with write_file or shell instead" in rules
    assert "say that you could not reach its window" in rules
    assert "no app is open for clicking" in user["content"]
