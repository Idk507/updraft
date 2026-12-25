"""Control Panel inside Explorer, Python files, and listings that go through a link."""

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from updraft_host.input import allowlist
from updraft_host.input.executor import Precondition
from updraft_host.tools import ToolRunner
from updraft_protocol import Command, UiaSnapshot, WindowInfo, rules

PANEL = "::{26EE0668-A00A-44D7-9371-BEB064C98683}\\8\\::{7B81BE6A-CE2B-4676-A29E-EB907A5126C5}"
ALL_ITEMS = "::{21EC2020-3AEA-1069-A2DD-08002B30309D}"


def command(kind: str, **args: Any) -> Command:
    return Command(cid="c1", kind=kind, args=args, verdict="allow")  # type: ignore[arg-type]


def verdict(kind: str, task: str = "", **args: Any) -> str:
    screen = UiaSnapshot(window=WindowInfo(hwnd=1, title="x", process="notepad.exe"), elements=[])
    return rules.review(command(kind, **args), screen, task).command.verdict


def test_writing_a_python_file_asks() -> None:
    assert verdict("write_file", path="demo/hello.py", content="x") == "confirm"
    assert verdict("write_file", path="demo/notes.txt", content="x") == "allow"
    assert verdict("shell", command="Rename-Item notes.txt conftest.py") == "confirm"


def folder_window(monkeypatch: pytest.MonkeyPatch, locations: list[str] | None) -> bool:
    monkeypatch.setattr(allowlist, "window_class", lambda hwnd: "CabinetWClass")
    monkeypatch.setattr(allowlist, "_locations", lambda hwnd: locations)
    window = allowlist.TargetWindow(7, 7, "Programs and Features", "explorer.exe")
    return allowlist.allowed(window, ["*"])


@pytest.mark.parametrize("where", [PANEL, ALL_ITEMS, PANEL.lower()])
def test_a_control_panel_page_in_explorer_is_never_acted_in(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    assert not folder_window(monkeypatch, ["C:\\Users\\x", where])


def test_an_ordinary_folder_is_still_allowed_and_an_unreadable_one_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert folder_window(monkeypatch, ["C:\\Users\\x\\Documents"])
    allowlist._seen_folders.clear()
    assert not folder_window(monkeypatch, None)
    assert not folder_window(monkeypatch, [])


@pytest.fixture(autouse=True)
def forget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowlist, "_seen_folders", {})


@pytest.fixture
def runner(tmp_path: Path) -> ToolRunner:
    return ToolRunner(tmp_path / "work", check_running=lambda: None, home=tmp_path / "home", timeout_s=30)


def junction(link: Path, target: Path) -> None:
    argv = ["cmd", "/c", "mklink", "/J", str(link), str(target)]
    subprocess.run(argv, check=True, capture_output=True)  # noqa: S603 - our own fixed command


@pytest.mark.parametrize("line", ["ls out", "Get-ChildItem -Recurse", "dir -s", "ls -r ."])
def test_a_quiet_listing_does_not_go_through_a_link_out_of_the_work_folder(
    runner: ToolRunner, tmp_path: Path, line: str
) -> None:
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "private-name.txt").write_text("x")
    (runner.workspace / "sub").mkdir(parents=True)
    junction(runner.workspace / ("out" if line == "ls out" else "sub\\out"), tmp_path / "secret")
    with pytest.raises(Precondition, match="link"):
        runner.run(command("shell", command=line), approved=False)


def test_an_ordinary_listing_and_a_link_that_stays_inside_still_work(runner: ToolRunner) -> None:
    (runner.workspace / "sub").mkdir(parents=True)
    (runner.workspace / "sub" / "a.txt").write_text("x")
    junction(runner.workspace / "again", runner.workspace / "sub")
    assert "a.txt" in runner.run(command("shell", command="Get-ChildItem -Recurse"), approved=False)


@pytest.mark.parametrize(
    "where",
    ["::{7B81BE6A-CE2B-4676-A29E-EB907A5126C5}", "::{4026492F-2F69-46B8-B9BF-5654FC07E423}"],
)
def test_a_panel_page_opened_under_its_own_id_is_refused(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    assert not folder_window(monkeypatch, [where])


@pytest.mark.parametrize(
    "where",
    [
        "D:\\work",
        "\\\\server\\share",
        "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}",
        "::{645FF040-5081-101B-9F08-00AA002F954E}",
        "::{F874310E-B6B7-47DC-BC84-B9E6B38F5903}",
    ],
)
def test_usual_places_stay_allowed(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    assert folder_window(monkeypatch, [where])


def test_a_hung_explorer_costs_one_short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    monkeypatch.setattr(allowlist, "_read_locations", lambda hwnd: release.wait(30) and [])
    asker = allowlist._ShellAsker()
    started = time.monotonic()
    assert [asker.ask(1), asker.ask(1), asker.ask(1)] == [None, None, None]
    assert time.monotonic() - started < 1.5
    release.set()


def test_a_listing_that_cannot_be_checked_for_links_is_refused(
    runner: ToolRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.workspace.mkdir(parents=True)

    def broken(path: object) -> object:
        raise OSError("no")

    monkeypatch.setattr(os, "scandir", broken)
    with pytest.raises(Precondition, match="link"):
        runner.run(command("shell", command="ls -Recurse"), approved=False)


GOD_MODE = "All.{ED7BA470-8E54-465E-825C-99712043E01C}"


@pytest.mark.parametrize(
    "where", [f"C:\\Users\\x\\Desktop\\{GOD_MODE}", f"D:\\{GOD_MODE}\\sub", f"D:\\{GOD_MODE.lower()}"]
)
def test_a_folder_that_is_really_a_windows_page_is_refused(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    assert not folder_window(monkeypatch, [where])


@pytest.mark.parametrize(
    ("kind", "args"),
    [
        ("make_folder", {"path": GOD_MODE}),
        ("write_file", {"path": f"{GOD_MODE}/a.txt", "content": "x"}),
        ("shell", {"command": f"New-Item -ItemType Directory {GOD_MODE}"}),
        ("shell", {"command": f"Rename-Item old '{GOD_MODE}'"}),
        ("open_app", {"app": "explorer", "path": GOD_MODE}),
        ("list_folder", {"path": GOD_MODE}),
    ],
)
def test_no_such_folder_is_made_or_opened(kind: str, args: dict[str, Any]) -> None:
    assert verdict(kind, **args) == "deny"
