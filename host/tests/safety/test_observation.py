"""Proposal docs/proposals/scope-controls.md stage S3: a command acts on what was looked at, or not at all,
and an approval is good for one execution. Real controller and real UIA reader, over a fake desktop."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import updraft_protocol as p
from updraft_host import __main__ as main
from updraft_host.__main__ import NO_APP, Controller
from updraft_host.audit import AuditLog
from updraft_host.input.allowlist import TargetWindow
from updraft_host.input.approval import Approval
from updraft_host.input.gate import DispatchRefused
from updraft_host.journal import Unsure
from updraft_host.readout import Readout
from updraft_host.receipts import Receipts
from updraft_host.uia.live import LiveUia, ScreenChanged

pytestmark = pytest.mark.safety

PID, HWND = 41, 100
Rect = tuple[int, int, int, int]


def box(rect: Rect) -> SimpleNamespace:
    return SimpleNamespace(left=rect[0], top=rect[1], right=rect[2], bottom=rect[3])


class Control:
    def __init__(
        self, kind: str, name: str, rect: Rect, *, aid: str = "", value: str | None = None,
        focused: bool = False,
    ) -> None:  # fmt: skip
        self.ControlTypeName, self.Name, self.AutomationId = f"{kind}Control", name, aid
        self.BoundingRectangle = box(rect)
        self.IsPassword, self.IsOffscreen, self.IsEnabled = False, False, True
        self.HasKeyboardFocus = focused
        self.value = value
        self.children: list[Control] = []

    def GetChildren(self) -> list[Control]:
        return self.children

    def GetValuePattern(self) -> Any:
        return None if self.value is None else SimpleNamespace(Value=self.value)

    def GetTextPattern(self) -> None:
        return None


class Desktop:
    """What ``uiautomation`` shows: one window of the app, its controls, and the focused one."""

    def __init__(self) -> None:
        self.save = Control("Button", "Save", (110, 120, 190, 150), aid="save")
        self.name = Control("Edit", "Name", (110, 170, 390, 200), aid="name", value="old", focused=True)
        self.clock = Control("Text", "Time", (110, 500, 200, 520), aid="clock")
        self.delete = Control("Button", "Delete", (210, 120, 290, 150), aid="delete")
        self.window = Control("Window", "App", (100, 100, 700, 600))
        self.window.children = [self.save, self.name, self.clock, self.delete]
        self.focused: Control = self.name
        self.windows = {HWND: self.window}
        self.owners = {HWND: PID}
        self.front = TargetWindow(HWND, PID, "App", "app.exe")

    def ControlFromHandle(self, hwnd: int) -> Control | None:
        return self.windows.get(hwnd)

    def GetFocusedControl(self) -> Control:
        return self.focused

    def move_window(self, dx: int, dy: int) -> None:
        for control in (self.window, *self.window.children):
            r = control.BoundingRectangle
            control.BoundingRectangle = box((r.left + dx, r.top + dy, r.right + dx, r.bottom + dy))


class Host:
    """The controller's own task methods, with a real audit log and a real UIA reader."""

    on_snapshot = Controller.on_snapshot
    take_snapshot = Controller.take_snapshot
    on_command = Controller.on_command
    execute = Controller.execute
    on_executed = Controller.on_executed
    on_confirmed = Controller.on_confirmed
    on_cancelled = Controller.on_cancelled
    complete = Controller.complete
    interrupt = Controller.interrupt
    check = Controller.check
    stale = Controller.stale
    answer_refused = Controller.answer_refused

    def __init__(self, directory: Path, desktop: Desktop, later: list[Any]) -> None:
        self.desktop, self.later = desktop, later
        self.audit = AuditLog(directory)
        self.drive, self.running, self.starting, self.spoken, self.tainted = True, True, False, False, False
        self.acted, self.paged, self.apps = False, False, ()
        self.saw_page = False
        self.paused_at, self.follow_up = -9.0, False
        self.run_id, self.task, self.last_say = 1, "fill in the form and save", ""
        self.last_own = False
        self.receipts, self.pending, self.before_open = Receipts(), {}, 0
        self.screen_changed = 0
        self.spent, self.spent_cid, self.card = "", "", None
        self.undo = None
        self.unsure = Unsure()
        self.mouse_only: set[tuple[int, ...]] = set()
        self.asking = False
        self.readout = Readout(SimpleNamespace(say=lambda text: None, stop=lambda: None))
        self.target: TargetWindow | None = desktop.front
        self.snapshot = NO_APP
        self.sent: list[Any] = []
        self.ran: list[tuple[str, str, bool]] = []
        self.cards: list[str] = []
        self.dropped: list[str] = []
        uia = LiveUia(desktop)
        self.shell = SimpleNamespace(
            bar=SimpleNamespace(set_answer=lambda _: None, set_message=lambda _: None),
            cursor=SimpleNamespace(set_state=lambda _: None, follow=lambda *a: None),
            dispatch_gate=lambda: SimpleNamespace(check_running=lambda: None),
            request_review=lambda summary, cid, **k: self.cards.append(cid),
            end_session=lambda: None,
            pause=lambda: None,
        )
        self.guard = SimpleNamespace(arm=lambda: None, disarm=lambda: None)
        self.link = SimpleNamespace(send=self.sent.append)
        self.worker = SimpleNamespace(submit=lambda job: job(uia))
        self.executed = SimpleNamespace(emit=self.on_executed)
        self.snapshot_ready = SimpleNamespace(emit=self.on_snapshot)
        self.progressed = SimpleNamespace(emit=lambda *a: None)
        self.take_snapshot()

    def message(self, text: str, *, log: bool = True) -> None:
        pass

    def finish_exit(self, *, failed: bool) -> None:
        pass

    def command(self, kind: str, name: str = "", cid: str = "c1", **args: Any) -> p.Command:
        """A command as the engine sends it: planned from the snapshot the host last sent."""
        target = next((e.eid for e in self.snapshot.elements if e.name == name), None)
        return p.Command(
            cid=cid, kind=kind, args=args, target=target, verdict="allow", observation=self.snapshot.id
        )

    def settle(self) -> None:
        """Run everything the controller put off with a timer."""
        while self.later:
            self.later.pop(0)()

    def results(self) -> list[p.ActionResult]:
        return [m for m in self.sent if isinstance(m, p.ActionResult)]


@pytest.fixture
def later(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    monkeypatch.setattr(main, "QTimer", SimpleNamespace(singleShot=lambda _ms, call: calls.append(call)))
    return calls


@pytest.fixture
def host(tmp_path: Path, later: list[Any], monkeypatch: pytest.MonkeyPatch) -> Host:
    desktop = Desktop()
    made = Host(tmp_path, desktop, later)

    class Hands:
        """Stands in for the input executor: records what would be done."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def run(
            self,
            command: p.Command,
            element: p.Element | None,
            *,
            approved: bool = False,
            drop: p.Element | None = None,
        ) -> None:
            if command.verdict == "confirm" and not approved:
                raise DispatchRefused("not_approved", "this command needs the user's approval first")
            made.ran.append((command.kind, element.name if element else "", approved))
            if drop is not None:
                made.dropped.append(drop.name)

    monkeypatch.setattr(main, "Executor", Hands)
    monkeypatch.setattr(main, "idle_ms", lambda: 10_000)
    monkeypatch.setattr(main.winapi, "set_pause_event", lambda: None)
    monkeypatch.setattr(main.allowlist, "foreground_window", lambda: desktop.front)
    monkeypatch.setattr(main.allowlist, "window_pid", desktop.owners.get)
    monkeypatch.setattr(main.allowlist, "bring_to_front", lambda hwnd: True)
    return made


def refused(host: Host, words: str) -> None:
    """Not run, the model is told why, and the host looks again."""
    assert not host.ran
    result = host.results()[-1]
    assert result.status == "precondition_failed" and words in (result.error or "")
    host.settle()
    after = host.sent[host.sent.index(result) + 1 :]
    assert [type(m) for m in after] == [p.UiaSnapshot] and host.running


def test_an_unchanged_target_runs_without_a_card(host: Host) -> None:
    host.on_command(host.command("click", "Save"))
    assert host.ran == [("click", "Save", False)] and not host.cards
    assert host.results()[-1].status == "ok"


def test_changes_elsewhere_in_the_window_do_not_refuse(host: Host) -> None:
    command = host.command("click", "Save")
    host.desktop.clock.Name = "Time 12:01"
    host.desktop.name.value = "something new"
    host.desktop.window.children.append(Control("Button", "Toast", (500, 500, 600, 540)))
    host.desktop.move_window(40, -30)  # and the whole window was moved
    host.desktop.save.BoundingRectangle = box((153, 93, 233, 123))  # a few pixels: a hover effect
    host.on_command(command)
    assert host.ran == [("click", "Save", False)]


@pytest.mark.parametrize(
    "change",
    [
        lambda c: setattr(c, "Name", "Delete all"),
        lambda c: setattr(c, "AutomationId", "delete-account"),
        lambda c: setattr(c, "ControlTypeName", "HyperlinkControl"),
        lambda c: setattr(c, "BoundingRectangle", box((110, 420, 190, 450))),
        lambda c: setattr(c, "IsOffscreen", True),
    ],
    ids=["name", "automation-id", "type", "moved", "hidden"],
)
def test_inv4_a_control_swapped_between_looking_and_acting_is_not_clicked(host: Host, change: Any) -> None:
    command = host.command("click", "Save")
    change(host.desktop.save)
    host.on_command(command)
    refused(host, "control")


def test_inv4_a_control_that_was_already_greyed_out_is_refused_as_greyed_out() -> None:
    # The host's rules deny a click on a control the snapshot shows disabled; the re-check refuses it too.
    desktop = Desktop()
    desktop.save.IsEnabled = False
    uia = LiveUia(desktop)
    snap = uia.snapshot(HWND, "App", "app.exe")
    save = next(e for e in snap.elements if e.name == "Save")
    assert not save.enabled
    command = p.Command(cid="c1", kind="click", target=save.eid, verdict="allow", observation=snap.id)
    with pytest.raises(ScreenChanged, match=r"^the target control is greyed out$"):
        uia.recheck(command, PID, desktop.front, desktop.owners.get)


def test_inv4_a_control_that_greys_out_after_the_look_is_refused_as_greyed_out(host: Host) -> None:
    command = host.command("click", "Save")
    host.desktop.save.IsEnabled = False
    host.on_command(command)
    refused(host, "the target control is greyed out")


def test_inv4_a_greyed_out_control_that_also_changed_is_refused_as_changed(host: Host) -> None:
    command = host.command("click", "Save")
    host.desktop.save.IsEnabled = False
    host.desktop.save.Name = "Delete all"
    host.on_command(command)
    refused(host, "moved, changed or went away")


def test_inv4_a_window_that_a_dialog_has_disabled_is_not_acted_on(host: Host) -> None:
    command = host.command("click", "Save")
    host.desktop.window.IsEnabled = False
    host.on_command(command)
    refused(host, "dialog")


def test_a_command_the_engine_refused_does_not_use_up_the_look(host: Host) -> None:
    command = host.command("click", "Save")
    host.on_command(command.model_copy(update={"cid": "c0", "verdict": "deny"}))
    host.on_command(command)
    assert host.ran == [("click", "Save", False)]


def test_inv4_another_window_of_the_app_in_front_is_not_acted_on(host: Host) -> None:
    command = host.command("click", "Save")
    host.desktop.front = TargetWindow(HWND + 1, PID, "Delete everything?", "app.exe")
    host.on_command(command)
    refused(host, "window")


@pytest.mark.parametrize("owner", [None, PID + 1], ids=["closed", "another process"])
def test_inv4_a_window_that_is_gone_is_not_acted_on(host: Host, owner: int | None) -> None:
    command = host.command("press", keys="tab")
    host.desktop.owners[HWND] = owner  # type: ignore[assignment]
    host.on_command(command)
    refused(host, "window")


def test_inv4_a_key_is_not_pressed_after_the_focus_moved(host: Host) -> None:
    command = host.command("press", keys="tab")
    host.desktop.focused = host.desktop.delete
    host.on_command(command)
    refused(host, "focus")


def test_a_key_is_pressed_when_the_focus_is_where_it_was(host: Host) -> None:
    host.on_command(host.command("press", keys="tab"))
    assert host.ran == [("press", "", False)]


def test_inv4_a_command_from_an_older_look_is_not_run(host: Host) -> None:
    old = host.command("click", "Save")
    host.take_snapshot()
    host.on_command(old)
    refused(host, "older")


def test_inv4_a_command_that_names_no_look_is_not_run(host: Host) -> None:
    host.on_command(host.command("click", "Save").model_copy(update={"observation": ""}))
    refused(host, "older")


def test_inv4_one_look_is_good_for_one_command(host: Host) -> None:
    command = host.command("click", "Save")
    host.on_command(command)
    host.on_command(command)  # delivered twice
    assert len(host.ran) == 1 and len(host.results()) == 1


def test_inv5_an_approved_command_runs_once_however_often_the_card_is_answered(host: Host) -> None:
    host.on_command(host.command("click", "Delete"))
    assert host.cards == ["c1"] and not host.ran
    host.on_confirmed("c1")
    host.on_confirmed("c1")
    host.settle()
    assert host.ran == [("click", "Delete", True)]
    assert sum(isinstance(m, p.ConfirmReply) for m in host.sent) == 1


def test_inv5_an_approval_is_for_one_execution_of_exactly_that_command() -> None:
    command = p.Command(cid="c1", kind="shell", args={"command": "Remove-Item a.txt"}, verdict="confirm")
    other = command.model_copy(update={"args": {"command": "Remove-Item b.txt"}})
    assert not Approval(command).take(other)
    approval = Approval(command)
    command.args["command"] = "Remove-Item b.txt"  # changed after the card was shown
    assert not approval.take(command)
    command.args["command"] = "Remove-Item a.txt"
    assert approval.take(command)
    assert not approval.take(command)


def test_inv5_a_used_approval_does_not_run_the_command_again(host: Host) -> None:
    host.on_command(host.command("click", "Delete"))
    approval = host.card
    assert approval is not None
    host.on_confirmed("c1")
    host.settle()
    host.execute(approval.command, approval=approval)
    assert len(host.ran) == 1
    assert host.results()[-1].status == "blocked" and "approval" in (host.results()[-1].error or "")


@pytest.mark.parametrize("what", ["window", "control", "look"])
def test_inv5_a_card_answered_after_the_screen_changed_does_nothing(host: Host, what: str) -> None:
    host.on_command(host.command("click", "Delete"))
    if what == "window":
        host.desktop.front = TargetWindow(HWND + 1, PID, "Another", "app.exe")
    elif what == "control":
        host.desktop.delete.AutomationId = "delete-everything"
    else:
        host.take_snapshot()
    host.on_confirmed("c1")
    host.later.pop(0)()  # the pause after the card, then dispatch
    refused(host, "")


def test_a_card_answered_over_an_unchanged_window_runs(host: Host) -> None:
    host.on_command(host.command("click", "Delete"))
    host.desktop.clock.Name = "Time 12:01"
    host.on_confirmed("c1")
    host.settle()
    assert host.ran == [("click", "Delete", True)]


def test_inv5_text_that_changed_while_the_card_was_up_is_not_replaced(host: Host) -> None:
    host.on_command(host.command("type", "Name", text="new", clear=True))
    assert host.cards == ["c1"]
    host.desktop.name.value = "a long letter written since"
    host.on_confirmed("c1")
    host.later.pop(0)()
    refused(host, "text")


def test_inv8_a_password_field_that_takes_the_focus_is_not_read(host: Host) -> None:
    class Secret(Control):
        @property
        def Name(self) -> str:  # type: ignore[override]
            raise AssertionError("read the name of a password field")

        @Name.setter
        def Name(self, value: str) -> None:
            pass

    command = host.command("press", keys="tab")
    host.desktop.focused = Secret("Edit", "", (110, 170, 390, 200))
    host.desktop.focused.IsPassword = True
    host.on_command(command)
    refused(host, "focus")


def test_inv4_a_control_that_vanishes_while_read_is_refused_and_looked_at_again(host: Host) -> None:
    command = host.command("click", "Save")

    def gone(_hwnd: int) -> None:
        raise OSError("the element is no longer available")

    host.desktop.ControlFromHandle = gone  # type: ignore[method-assign]
    host.on_command(command)
    assert not host.ran and host.results()[-1].status == "precondition_failed"


def test_a_second_command_from_a_used_look_is_answered(host: Host) -> None:
    host.on_command(host.command("click", "Save", cid="c1"))
    host.on_command(host.command("click", "Save", cid="c2"))
    assert len(host.ran) == 1
    assert [(r.ref, r.status) for r in host.results()][-1] == ("c2", "precondition_failed")


def test_inv4_a_key_is_not_pressed_when_the_focus_cannot_be_read(host: Host) -> None:
    host.desktop.GetFocusedControl = lambda: None  # type: ignore[method-assign]
    host.take_snapshot()
    host.on_command(host.command("press", keys="tab"))
    refused(host, "focus")


def said(host: Host) -> list[str]:
    heard: list[str] = []
    host.message = lambda text, *, log=True: heard.append(text)  # type: ignore[method-assign]
    return heard


def press_refused(host: Host, times: int) -> None:
    for _ in range(times):
        host.on_command(host.command("press", keys="tab"))
        host.settle()


def test_inv4_a_focus_that_cannot_be_read_stops_the_task_after_three_tries(host: Host) -> None:
    heard = said(host)
    host.desktop.GetFocusedControl = lambda: None  # type: ignore[method-assign]
    host.take_snapshot()
    press_refused(host, 2)
    assert host.running
    press_refused(host, 1)
    assert not host.running and not host.ran and "the keyboard focus cannot be read" in heard[-1]
    assert isinstance(host.sent[-1], p.UserInterrupt) and len(host.results()) == 3


def test_inv4_a_target_that_keeps_renaming_stops_the_task_after_three_tries(host: Host) -> None:
    heard = said(host)
    for name in ("Save 1", "Save 2", "Save 3"):
        command = host.command("click", host.desktop.save.Name)
        host.desktop.save.Name = name
        host.on_command(command)
        host.settle()
    assert not host.running and "the target control moved, changed or went away" in heard[-1]


def test_a_step_that_runs_starts_the_count_of_refusals_again(host: Host) -> None:
    for _ in range(2):
        for _ in range(2):
            command = host.command("press", keys="tab")
            host.desktop.focused = host.desktop.delete
            host.on_command(command)
            host.settle()
            host.desktop.focused = host.desktop.name
            host.take_snapshot()
        host.on_command(host.command("click", "Save"))
        host.settle()
    assert host.running and len(host.ran) == 2


@pytest.mark.parametrize("in_front", ["the chosen one", "a popup of another app"])
def test_inv5_after_a_switch_only_the_chosen_window_is_worked_in(
    host: Host, monkeypatch: pytest.MonkeyPatch, in_front: str
) -> None:
    host.may_switch = lambda chosen: True  # type: ignore[attr-defined]
    host.apps = ("*",)
    other = p.OpenWindow(wid="w1", hwnd=200, process="other.exe")
    host.snapshot = host.snapshot.model_copy(update={"windows": [other]})
    focused: list[int] = []
    monkeypatch.setattr(main.windows, "focus", lambda hwnd, check: focused.append(hwnd) or True)
    hwnd = 200 if in_front == "the chosen one" else 300
    host.desktop.front = TargetWindow(hwnd, 42, "O", "other.exe")
    command = p.Command(
        cid="c9", kind="switch_window", target="w1", observation=host.snapshot.id, verdict="allow"
    )
    host.on_command(command)
    assert focused == [200]
    assert (host.target is not None and host.target.hwnd == 200) == (in_front == "the chosen one")


def test_inv7_the_host_remembers_that_the_task_worked_in_a_page(host: Host) -> None:
    page = p.UiaSnapshot(id="n", window=p.WindowInfo(hwnd=1, title="", process="chrome.exe"), elements=[])
    host.on_snapshot(host.run_id, page, "")
    assert not host.paged  # it only happened to be in front
    host.acted = True
    host.on_snapshot(host.run_id, page, "")
    write = p.Command(cid="c", kind="write_file", args={"path": "a.txt", "content": "x"}, verdict="allow")
    assert host.paged and host.check(write)[0].verdict == "confirm"


def test_inv7_the_host_counts_a_page_carried_into_the_next_app(host: Host) -> None:
    page = p.UiaSnapshot(id="n", window=p.WindowInfo(hwnd=1, title="", process="chrome.exe"), elements=[])
    host.on_snapshot(host.run_id, page, "")  # the task began with a page in front
    assert not host.paged
    nothing = p.UiaSnapshot(id="m", window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])
    host.on_snapshot(host.run_id, nothing, "")  # the engine may carry the text even with no window
    assert host.paged


def test_inv8_a_folder_window_gone_to_control_panel_is_not_looked_at_or_acted_in(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked = len(host.sent)
    command = host.command("click", "Save")
    monkeypatch.setattr(main.allowlist, "is_control_panel", lambda window: True)
    host.on_command(command)
    host.settle()
    assert host.ran == [] and "Control Panel" in (host.results()[-1].error or "")
    assert all(not m.elements for m in host.sent[looked:] if isinstance(m, p.UiaSnapshot))


def drag(host: Host) -> None:
    to = next(e.eid for e in host.snapshot.elements if e.name == "Delete")
    host.on_command(host.command("drag", "Save", to=to))


def test_inv5_a_drag_asks_and_then_runs_with_both_ends(host: Host) -> None:
    drag(host)
    assert host.cards == ["c1"] and not host.ran
    host.on_confirmed("c1")
    host.settle()
    assert host.ran == [("drag", "Save", True)] and host.dropped == ["Delete"]


@pytest.mark.parametrize("end", ["save", "delete"])
def test_a_drag_is_refused_if_either_end_moved_while_the_card_was_up(host: Host, end: str) -> None:
    drag(host)
    getattr(host.desktop, end).BoundingRectangle = box((400, 400, 480, 430))
    host.on_confirmed("c1")
    host.settle()
    assert not host.ran
    assert any(r.status == "precondition_failed" and "moved" in (r.error or "") for r in host.results())
