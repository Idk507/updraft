""" "Undo that": the host alone restores a file that Updraft replaced, after a Confirm card."""

# The Controller's own methods run on a stand-in, as in test_observation, which mypy cannot follow.
# mypy: disable-error-code="misc, attr-defined, assignment"

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_observation as seen
import updraft_protocol as p
from updraft_host.__main__ import Controller
from updraft_host.input.executor import Precondition
from updraft_host.input.gate import DispatchRefused
from updraft_host.tools import ToolRunner

pytestmark = pytest.mark.safety


@pytest.fixture(autouse=True)
def no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UPDRAFT_UNDO", raising=False)


def runner_in(tmp_path: Path) -> ToolRunner:
    (tmp_path / "work").mkdir(exist_ok=True)
    return ToolRunner(tmp_path / "work", check_running=lambda: None, home=tmp_path / "home")


def replace(runner: ToolRunner, path: str, content: str) -> None:
    command = p.Command(cid="c1", kind="write_file", args={"path": path, "content": content}, verdict="allow")
    runner.run(command, approved=False)


def changed(tmp_path: Path) -> tuple[ToolRunner, Path]:
    runner = runner_in(tmp_path)
    target = runner.workspace / "notes.txt"
    target.write_text("first")
    replace(runner, "notes.txt", "second")
    return runner, target


def entry(runner: ToolRunner, original: Path, copy: Path) -> None:
    folder = runner.undo_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "index.jsonl").open("a", encoding="utf-8") as index:
        index.write(json.dumps({"original": str(original), "copy": str(copy)}) + "\n")


def test_inv5_undo_saves_the_current_version_before_restoring(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    assert change is not None and change.original == target.resolve() and change.saved
    saved = runner.restore(change)
    assert target.read_text() == "first"
    assert saved is not None and saved.read_text() == "second"
    again = runner.last_change()
    assert again is not None
    runner.restore(again)
    assert target.read_text() == "second"
    assert not list(runner.workspace.glob("*.tmp"))


def test_inv5_a_restore_that_fails_leaves_the_same_undo_on_offer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    assert change is not None

    def locked(*_: object) -> None:
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr("updraft_host.tools._swap_in", locked)
        with pytest.raises(PermissionError):
            runner.restore(change)
    assert runner.last_change() == change
    assert target.read_text() == "second"
    assert not list(runner.workspace.glob("*.tmp"))


def test_inv5_a_write_that_cannot_open_the_file_does_not_replace_the_undo(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    target.chmod(stat.S_IREAD)
    try:
        with pytest.raises(Precondition):
            replace(runner, "notes.txt", "third")
    finally:
        target.chmod(stat.S_IWRITE | stat.S_IREAD)
    assert runner.last_change() == change


def test_inv10_a_restore_that_cannot_be_noted_still_counts_as_done(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    assert change is not None
    index = runner.undo_folder() / "index.jsonl"
    index.chmod(stat.S_IREAD)
    try:
        saved = runner.restore(change)
    finally:
        index.chmod(stat.S_IWRITE | stat.S_IREAD)
    assert target.read_text() == "first"
    assert saved is not None and saved.read_text() == "second"


def test_a_hidden_file_can_be_replaced_and_undone(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    subprocess.run(["attrib", "+h", str(target)], check=True)  # noqa: S603, S607 - fixed argv
    replace(runner, "notes.txt", "third")
    assert target.read_text() == "third"
    change = runner.last_change()
    assert change is not None and change.copy.read_text() == "second"


def test_a_deleted_file_comes_back(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    target.unlink()
    change = runner.last_change()
    assert change is not None and runner.restore(change) is None
    assert target.read_text() == "first"


def test_a_broken_last_line_is_skipped_and_an_empty_index_is_nothing(tmp_path: Path) -> None:
    assert runner_in(tmp_path).last_change() is None
    runner, target = changed(tmp_path)
    with (runner.undo_folder() / "index.jsonl").open("a", encoding="utf-8") as index:
        index.write('{"time": "2026\n[1]\n')
    change = runner.last_change()
    assert change is not None and change.original == target.resolve()


@pytest.mark.parametrize("where", ["elsewhere/x.txt", "home/AppData/x.txt", "home/.updraft/settings.json"])
def test_inv4_a_target_outside_the_users_folders_is_refused(tmp_path: Path, where: str) -> None:
    runner = runner_in(tmp_path)
    target = tmp_path / where
    target.parent.mkdir(parents=True)
    target.write_text("mine")
    copy = runner.undo_folder() / "c.txt"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text("planted")
    entry(runner, target.resolve(), copy)
    change = runner.last_change()
    assert change is not None and runner.why_not_restore(change)
    with pytest.raises(Precondition):
        runner.restore(change)
    assert target.read_text() == "mine"


def test_inv4_a_copy_outside_the_undo_folder_is_refused(tmp_path: Path) -> None:
    runner = runner_in(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    for copy in (secret, runner.undo_folder() / ".." / ".." / ".." / "secret.txt"):
        entry(runner, runner.workspace.resolve() / "out.txt", copy)
        change = runner.last_change()
        assert change is not None and "copy" in runner.why_not_restore(change)


def test_inv4_a_junction_on_the_way_to_the_target_is_refused(tmp_path: Path) -> None:
    runner, _ = changed(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = runner.workspace / "out"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(elsewhere)], capture_output=True)  # noqa: S603, S607
    if made.returncode != 0:
        pytest.skip("cannot make a junction here")
    good = runner.last_change()
    assert good is not None
    entry(runner, runner.workspace.resolve() / "out" / "x.txt", good.copy)
    change = runner.last_change()
    assert change is not None and "link" in runner.why_not_restore(change)


def test_inv2_nothing_is_replaced_once_the_task_is_stopped(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    calls: list[int] = []

    def check() -> None:
        calls.append(1)
        if len(calls) > 1:  # stopped between the start and the replace
            raise DispatchRefused("paused", "stopped")

    runner.check_running = check
    change = runner.last_change()
    assert change is not None
    with pytest.raises(DispatchRefused):
        runner.restore(change)
    assert target.read_text() == "second" and not list(runner.workspace.glob("*.tmp"))


class UndoHost(seen.Host):
    on_task = Controller.on_task
    offer_undo = Controller.offer_undo
    run_undo = Controller.run_undo
    on_undone = Controller.on_undone
    end_undo = Controller.end_undo

    def tools(self, check_running: Any = lambda: None, progress: Any = None) -> ToolRunner:
        runner = runner_in(self.home)
        runner.check_running = check_running
        return runner

    def ensure_bar(self) -> bool:
        return True


@pytest.fixture
def made(tmp_path: Path, later: list[Any], host: seen.Host) -> UndoHost:  # ``host`` sets up the patches
    changed(tmp_path)
    made = UndoHost(tmp_path / "audit", seen.Desktop(), later)
    made.home = tmp_path
    made.running, made.settings, made.undo = False, None, None
    made.task = "fill in the form"  # paused
    made.shell.is_blocked = False
    made.shell.start_session = lambda: None
    made.readout = SimpleNamespace(stop=lambda: None)
    made.voice = SimpleNamespace(cancel=lambda: None)
    made.undone = SimpleNamespace(emit=made.on_undone)
    made.sent.clear()
    return made


later = seen.later
host = seen.host


def test_inv5_typing_undo_shows_a_card_and_restores_only_after_confirm(
    made: UndoHost, tmp_path: Path
) -> None:
    target = tmp_path / "work" / "notes.txt"
    made.on_task("Undo that.")
    assert len(made.cards) == 1 and target.read_text() == "second"
    made.on_confirmed("some-other-card")
    assert target.read_text() == "second"
    made.on_confirmed(made.cards[0])
    assert target.read_text() == "first" and not made.running
    assert made.task == "fill in the form" and not made.sent  # the engine never heard of it


@pytest.mark.parametrize("reason", ["user", "timeout", "unavailable"])
def test_inv5_a_cancelled_undo_card_changes_nothing(made: UndoHost, tmp_path: Path, reason: str) -> None:
    made.on_task("undo")
    made.on_cancelled(made.cards[0], reason)
    made.on_confirmed(made.cards[0])  # too late
    assert (tmp_path / "work" / "notes.txt").read_text() == "second"
    assert not made.running and made.task == "fill in the form"


def test_inv3_stop_drops_the_undo_card(made: UndoHost, tmp_path: Path) -> None:
    made.on_task("undo")
    made.interrupt("stop_button", "Stopped.")
    made.on_confirmed(made.cards[0])
    assert (tmp_path / "work" / "notes.txt").read_text() == "second" and made.undo is None


def test_watch_only_undo_touches_nothing(made: UndoHost, tmp_path: Path) -> None:
    made.drive = False
    made.on_task("undo")
    assert not made.cards and (tmp_path / "work" / "notes.txt").read_text() == "second"


def test_inv5_a_file_edited_during_the_restore_is_left_alone(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    assert change is not None
    calls = []

    def edit_meanwhile() -> None:
        calls.append(1)
        if len(calls) == 2:
            target.write_text("typed by the user")

    runner.check_running = edit_meanwhile
    with pytest.raises(Precondition):
        runner.restore(change)
    assert target.read_text() == "typed by the user"


def test_a_restored_file_stays_hidden(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    subprocess.run(["attrib", "+h", str(target)], check=True)  # noqa: S603, S607 - fixed argv
    change = runner.last_change()
    assert change is not None
    runner.restore(change)
    assert target.read_text() == "first" and target.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN


def test_an_index_that_cannot_be_read_is_not_taken_for_empty(tmp_path: Path) -> None:
    runner = runner_in(tmp_path)
    (runner.undo_folder() / "index.jsonl").mkdir(parents=True)
    with pytest.raises(OSError):
        runner.last_change()


def test_inv5_a_file_that_appears_during_the_restore_is_left_alone(tmp_path: Path) -> None:
    runner, target = changed(tmp_path)
    change = runner.last_change()
    assert change is not None
    target.unlink()
    calls = []

    def appear() -> None:
        calls.append(1)
        if len(calls) == 2:
            target.write_text("typed by the user")

    runner.check_running = appear
    with pytest.raises(Precondition):
        runner.restore(change)
    assert target.read_text() == "typed by the user"
