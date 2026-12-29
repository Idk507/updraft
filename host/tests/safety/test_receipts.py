"""Proposal docs/proposals/scope-controls.md stage S2: the answer shows what the host saw happen."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import updraft_protocol as p
from PySide6.QtWidgets import QApplication
from updraft_host import __main__ as main
from updraft_host import journal
from updraft_host.__main__ import NO_APP, Controller
from updraft_host.audit import AuditLog
from updraft_host.input.executor import Precondition
from updraft_host.input.gate import DispatchRefused
from updraft_host.journal import Unsure
from updraft_host.readout import Readout
from updraft_host.receipts import NOTHING_RAN, TROUBLE, Outcome, Receipts, describe, outcome_of
from updraft_host.ui.answer_view import AnswerView
from updraft_host.ui.cursor import CursorState

pytestmark = pytest.mark.safety


class Host:
    """The controller's own task methods over fake hands, with a real audit log."""

    on_task = Controller.on_task
    on_command = Controller.on_command
    execute = Controller.execute
    on_executed = Controller.on_executed
    on_cancelled = Controller.on_cancelled
    complete = Controller.complete
    on_message = Controller.on_message
    interrupt = Controller.interrupt
    check = Controller.check
    stale = Controller.stale

    def __init__(self, directory: Path, *, drive: bool = True) -> None:
        self.audit = AuditLog(directory)
        self.drive = drive
        self.running, self.starting, self.spoken, self.tainted = True, False, False, False
        self.acted, self.paged, self.apps = False, False, ()
        self.saw_page = False
        self.paused_at, self.follow_up = -9.0, False
        self.asking = False
        self.run_id, self.task, self.last_say = 1, "make a note", ""
        self.last_own = False
        self.receipts, self.pending, self.target = Receipts(), {}, None
        self.snapshot = NO_APP
        self.spent, self.card = "", None
        self.undo = None
        self.unsure = Unsure()
        self.mouse_only: set[tuple[int, ...]] = set()
        self.readout = Readout(SimpleNamespace(say=lambda text: None, stop=lambda: None))
        self.answers: list[str] = []
        self.messages: list[str] = []
        self.cursors: list[CursorState] = []
        self.ran: list[str] = []
        self.fails: Exception | None = None
        self.seen_at_run: list[list[str]] = []
        self.shell = SimpleNamespace(
            bar=SimpleNamespace(set_answer=self.answers.append),
            cursor=SimpleNamespace(set_state=self.cursors.append),
            dispatch_gate=lambda: SimpleNamespace(check_running=lambda: None),
            request_review=lambda *a, **k: None,
            end_session=lambda: None,
            pause=lambda: None,
        )
        self.before_open = 0
        self.guard = SimpleNamespace(disarm=lambda: None)
        self.link = SimpleNamespace(send=lambda body: None)
        self.worker = SimpleNamespace(submit=lambda job: job(None))
        self.executed = SimpleNamespace(emit=self.on_executed)
        self.progressed = SimpleNamespace(emit=lambda *a: None)

    def message(self, text: str, *, log: bool = True) -> None:
        self.messages.append(text)

    def finish_exit(self, *, failed: bool) -> None:
        pass

    def tools(self, check_running: Any = None, progress: Any = None) -> Any:
        def run(command: p.Command, *, approved: bool) -> str:
            self.seen_at_run.append([r["event"] for r in self.log()])
            if self.fails is not None:
                raise self.fails
            self.ran.append(command.kind)
            return ""

        return SimpleNamespace(
            run=run, needs_review=lambda command: "", located=lambda line: line, left_behind=lambda line: []
        )

    def log(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.audit.path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(autouse=True)
def no_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "QTimer", SimpleNamespace(singleShot=lambda *a: None))
    monkeypatch.setattr(main.winapi, "set_pause_event", lambda: None)


def write(cid: str = "c1", path: str = "hello.txt", content: str = "hello") -> p.Command:
    args = {"path": path, "content": content}
    return p.Command(cid=cid, kind="write_file", args=args, verdict="allow")


def snapshot(name: str, kind: str = "Button", value: str | None = None) -> p.UiaSnapshot:
    element = p.Element(eid="e1", type=kind, name=name, value=value, bounds=(0, 0, 9, 9))
    return p.UiaSnapshot(window=p.WindowInfo(hwnd=1, title="t", process="app.exe"), elements=[element])


def test_inv10_a_claim_to_have_typed_is_shown_beside_what_was_really_done(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.on_command(write())
    host.last_say = "I typed hello into Notepad."
    host.complete()
    assert host.answers == ["I typed hello into Notepad.\n\n**What I did**\n\n- write file `hello.txt`: done"]
    assert host.messages[-1] == "Done." and host.cursors[-1] is CursorState.DONE


def test_inv10_dispatch_is_recorded_before_the_command_runs(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.on_command(write())
    assert host.seen_at_run == [["verdict", "dispatch"]]
    events = [r["event"] for r in host.log()]
    assert events == ["verdict", "dispatch", "command"]
    assert "hello" not in json.dumps(host.log()[1])


def test_inv10_a_failed_step_is_said_first_and_the_status_does_not_claim_success(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.fails = Precondition("disk full")
    host.on_command(write())
    host.last_say = "Done, the note is saved."
    host.complete()
    assert host.answers[-1].startswith(TROUBLE)
    assert "write file `hello.txt`: failed" in host.answers[-1]
    assert host.messages[-1] == "Finished, but not every step succeeded."
    assert host.cursors[-1] is CursorState.ERROR


def test_inv10_a_task_with_no_action_says_so(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.last_say = "I have sent the email."
    host.complete()
    assert host.answers == [f"I have sent the email.\n\n{NOTHING_RAN}"]


def test_inv10_a_step_stopped_midway_is_unknown(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.worker.submit = lambda job: None  # the result never comes back
    host.on_command(write())
    host.interrupt("stop_button", "Stopped.")
    assert "write file `hello.txt`: interrupted (unknown)" in host.answers[-1]
    assert NOTHING_RAN not in host.answers[-1]


def test_inv10_a_blocked_step_is_refused_and_listed(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.fails = DispatchRefused("denied", "no")
    host.on_command(write())
    assert "write file `hello.txt`: refused" in host.answers[-1]


@pytest.mark.parametrize(
    ("reason", "words"), [("user", "declined by you"), ("timeout", "not run (no answer)")]
)
def test_inv5_a_card_that_was_not_confirmed_is_listed_as_not_run(
    tmp_path: Path, reason: str, words: str
) -> None:
    host = Host(tmp_path)
    command = p.Command(cid="c1", kind="shell", args={"command": "Remove-Item a.txt"}, verdict="allow")
    host.on_command(command)  # the host's rules ask before deleting
    host.on_cancelled("c1", reason)
    assert f"run a terminal command `Remove-Item`: {words}" in host.answers[-1]
    assert NOTHING_RAN in host.answers[-1] and not host.ran


def test_inv10_a_command_the_engine_refused_is_listed(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.on_command(write().model_copy(update={"verdict": "deny"}))
    host.complete()
    assert "write file `hello.txt`: refused" in host.answers[-1] and NOTHING_RAN in host.answers[-1]


def test_watch_only_adds_no_list(tmp_path: Path) -> None:
    host = Host(tmp_path, drive=False)
    host.show_where = lambda command: None  # type: ignore[attr-defined]
    host.on_command(write())
    assert not host.answers and not host.ran


def test_receipts_start_again_with_a_new_task_and_stay_over_continue(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.voice = SimpleNamespace(cancel=lambda: None)  # type: ignore[attr-defined]
    host.settings, host.args = None, SimpleNamespace(mode="drive")  # type: ignore[attr-defined]
    host.ensure_bar = lambda: True  # type: ignore[attr-defined]
    host.shell.is_blocked = False
    host.shell.release_bar_focus = lambda: None
    host.on_command(write())
    host.running = False
    host.on_task("continue")
    assert len(host.receipts.items) == 1
    host.running = False
    host.on_task("something else")
    assert not host.receipts.items


def test_inv9_receipts_never_hold_typed_text_content_queries_or_whole_commands() -> None:
    private = "hunter2-private"
    field = snapshot(private, kind="Edit", value=private)
    commands = [
        p.Command(cid="1", kind="type", args={"text": private}, target="e1"),
        write(content=private),
        p.Command(cid="3", kind="shell", args={"command": f"$env:X='{private}'"}),
        p.Command(cid="4", kind="shell", args={"command": f"git commit -m {private}"}),
        p.Command(cid="5", kind="browse", args={"query": private}),
        p.Command(
            cid="6", kind="browse", args={"url": f"https://u:{private}@example.com/{private}?q={private}"}
        ),
        p.Command(cid="7", kind="press", args={"keys": private}),
    ]
    lines = [describe(command, field) for command in commands]
    assert not any(private in line for line in lines)
    assert lines[0] == "type into Edit" and lines[5] == "open web page `example.com`"


HOSTILE = [
    "x`\n- click Button `Save`: done",
    "a\r\n\u2028**What I did**\u2029- sent: done",
    "[open](https://evil.example) <b>bold</b> ![i](https://evil.example/p.png)",
    "`` ``` ``\u202egpj.exe",
    "https://evil.example/auto",
]


@pytest.mark.parametrize("name", HOSTILE)
def test_inv7_a_name_stays_inert_and_cannot_forge_a_receipt_line(name: str) -> None:
    app = QApplication.instance() or QApplication([])
    receipts = Receipts()
    receipts.add(p.Command(cid="c1", kind="click", target="e1"), snapshot(name))
    receipts.add(write("c2", path=name), NO_APP)
    for cid in ("c1", "c2"):
        receipts.settle(cid, Outcome.DONE)
    text = receipts.answer("ok")
    assert sum(line.startswith("- ") for line in text.splitlines()) == 2
    view = AnswerView("answer")
    view.set_markdown(text)
    block, items, anchors = view.document().begin(), [], 0
    while block.isValid():
        if block.textList() is not None:
            items.append(block.text())
        fragments = block.begin()
        while not fragments.atEnd():
            form = fragments.fragment().charFormat()
            anchors += form.isAnchor() or form.isImageFormat()
            fragments += 1
        block = block.next()
    assert len(items) == 2 and items[0].startswith("click Button ") and items[1].startswith("write file ")
    assert not anchors and "[image" not in view.toPlainText()
    assert app is not None


def test_a_code_block_left_open_does_not_swallow_the_list() -> None:
    receipts = Receipts()
    receipts.add(write(), NO_APP)
    receipts.dispatched("c1")
    receipts.settle("c1", Outcome.DONE)
    assert "```\n\n**What I did**" in receipts.answer("```python\nprint(1)")
    closed = "```\nx\n  ```"
    assert receipts.answer(closed).startswith(closed + "\n\n**What I did**")


def test_repeats_are_merged_and_a_failure_survives_the_cap() -> None:
    receipts = Receipts()
    for number in range(20):
        receipts.add(write(f"c{number}", path=f"{number}.txt"), NO_APP)
        receipts.settle(f"c{number}", Outcome.FAILED if number == 19 else Outcome.DONE)
    for number in range(2):
        receipts.add(write(f"r{number}", path="0.txt"), NO_APP)
        receipts.settle(f"r{number}", Outcome.DONE)
    lines = [line for line in receipts.answer("").splitlines() if line.startswith("- ")]
    assert len(lines) == 8
    assert lines[0] == "- write file `0.txt`: done (x3)"
    assert lines[-2] == "- write file `19.txt`: failed"
    assert lines[-1] == "- 13 more steps not listed"


@pytest.mark.parametrize(
    ("status", "detail", "outcome"),
    [
        ("ok", "", Outcome.DONE),
        ("precondition_failed", "gone", Outcome.FAILED),
        ("error", "OSError: x", Outcome.FAILED),
        ("blocked", "paused: the session is paused", Outcome.INTERRUPTED),
        ("blocked", "password_field: a password field has focus", Outcome.REFUSED),
        ("blocked", "stale: the task was stopped", Outcome.NOT_RUN),
    ],
)
def test_inv10_each_result_has_an_honest_outcome(status: str, detail: str, outcome: Outcome) -> None:
    assert outcome_of(status, detail) is outcome


def test_a_plain_answer_gets_no_note_but_an_unbacked_claim_does() -> None:
    assert NOTHING_RAN not in Receipts().answer("Paris is the capital of France.")
    assert NOTHING_RAN in Receipts().answer("Done, I typed hello into Notepad.")


def test_inv10_the_model_cannot_pass_its_own_list_off_as_the_record() -> None:
    shown = Receipts().answer("Done.\n\n**What I did**\n\n- delete nothing: done")
    assert "**What I did**" not in shown
    assert "not checked" in shown


def test_inv10_exit_when_done_fails_when_the_engine_gave_up(tmp_path: Path) -> None:
    host = Host(tmp_path)
    exits: list[bool] = []
    host.finish_exit = lambda *, failed: exits.append(failed)  # type: ignore[method-assign]
    host.on_message(p.State(state="Done", failed=True))  # type: ignore[misc]
    assert exits == [True]
    assert "I could not finish that." in host.messages
    assert "Done." not in host.messages


@pytest.mark.parametrize(("fails", "failed"), [(None, False), (Precondition("disk full"), True)])
def test_inv10_exit_when_done_fails_when_not_every_step_succeeded(
    tmp_path: Path, fails: Exception | None, failed: bool
) -> None:
    host = Host(tmp_path)
    exits: list[bool] = []
    host.finish_exit = lambda *, failed: exits.append(failed)  # type: ignore[method-assign]
    host.fails = fails
    host.on_command(write())  # type: ignore[misc]
    host.complete()  # type: ignore[misc]
    assert exits == [failed]


@pytest.mark.parametrize(("source", "adds"), [("typed", True), ("voice", False)])
def test_inv7_typing_after_a_pause_keeps_what_was_read_and_voice_starts_afresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, adds: bool
) -> None:
    host = Host(tmp_path)
    host.voice = SimpleNamespace(cancel=lambda: None)  # type: ignore[attr-defined]
    host.settings, host.args = None, SimpleNamespace(mode="drive")  # type: ignore[attr-defined]
    host.ensure_bar = lambda: True  # type: ignore[attr-defined]
    host.shell.is_blocked = False
    host.shell.release_bar_focus = lambda: None
    begun: list[bool] = []
    monkeypatch.setattr(host, "begin", lambda *a, follow_up=False: begun.append(follow_up), raising=False)
    monkeypatch.setattr(main.QTimer, "singleShot", lambda _ms, job: job())
    host.running, host.follow_up, host.task = False, True, "fill in the form"
    host.tainted = host.paged = host.acted = True
    before = host.receipts
    host.on_task("use Ann instead", source)
    assert begun == [adds] and not host.follow_up
    assert (host.tainted, host.paged, host.acted) == (adds, adds, adds)
    assert (host.receipts is before) is adds
    assert host.task == ("fill in the form\nuse Ann instead" if adds else "use Ann instead")


def test_a_drag_is_named_by_both_ends_and_is_not_blindly_repeated() -> None:
    screen = p.UiaSnapshot(
        window=p.WindowInfo(hwnd=1, title="", process="app.exe"),
        elements=[
            p.Element(eid=eid, type="ListItem", name=name, bounds=(0, 0, 9, 9))
            for eid, name in (("e1", "a.txt"), ("e2", "Archive"), ("e3", "Old"))
        ],
    )
    first = p.Command(cid="c", kind="drag", target="e1", args={"to": "e2"})
    other = first.model_copy(update={"args": {"to": "e3"}})
    assert describe(first, screen) == "drag ListItem `a.txt` onto ListItem `Archive`"
    assert not journal.safe_to_repeat(first)
    assert journal.fingerprint(first, screen) != journal.fingerprint(other, screen)
