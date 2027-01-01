"""Updraft: the host process and entry point.

    python -m updraft_host                  # the mode chosen in Settings; it acts unless you pick Watch only
    python -m updraft_host --mode watch     # plans and shows the next step, touches nothing
    python -m updraft_host --mode drive     # acts, only inside allowlisted apps (ADR 0006)
    python -m updraft_host --demo           # also opens the fixture app to try it on

It starts the guard process and the engine process, shows the command bar, and connects them:
bar -> engine (task + UIA snapshot) -> engine plans and gates -> host re-checks and executes -> new snapshot.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import updraft_protocol as p
from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox
from updraft_protocol import rules
from updraft_protocol.questions import is_memory_edit, is_question, is_undo
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from updraft_host import journal, keys, launch, preferences
from updraft_host.audio import Microphone, Recorder, WavFile
from updraft_host.audit import AuditLog
from updraft_host.guard.client import GuardClient, GuardError
from updraft_host.hotkey import Hotkey
from updraft_host.input import allowlist, glide
from updraft_host.input.approval import Approval
from updraft_host.input.executor import Executor, Precondition, Unfinished
from updraft_host.input.gate import DispatchRefused
from updraft_host.input.idle import idle_ms
from updraft_host.instance import SingleInstance
from updraft_host.overlay import winapi
from updraft_host.readout import Readout, SapiSpeaker
from updraft_host.receipts import HEADING, Outcome, Receipts, outcome_of
from updraft_host.receipts import describe as describe_step
from updraft_host.shell import Activity, OverlayShell, ShellError
from updraft_host.tools import KINDS as TOOL_KINDS
from updraft_host.tools import ToolRunner, redact
from updraft_host.tools.undo import Change
from updraft_host.tray import Tray
from updraft_host.ui.command_bar import BarState
from updraft_host.ui.cursor import CursorState
from updraft_host.ui.review_pill import PillStrings, split_summary
from updraft_host.ui.settings import SettingsDialog
from updraft_host.uia import windows
from updraft_host.uia.actions import Background
from updraft_host.uia.live import LiveUia, ScreenChanged
from updraft_host.voice import Voice

SETTLE_MS = 800  # let the user's hand leave the mouse or keyboard before the guard starts watching
IDLE_MS = 400  # a click or keystroke waits until the user's hands have been still this long
AFTER_ACTION_MS = 700  # let the app react before the next snapshot
OPEN_RETRY_MS = 500
OPEN_RETRIES = 12  # with the first wait, an app gets about 8 s to show its window
AFTER_OPEN_MS = 2500  # an app that was just opened needs longer to show its window
MAX_SCREEN_CHANGED = 3  # this many steps in a row refused because the screen did not hold still: stop
REVIEW_S = 30  # a timeout ends the task, so there is time to look away and back
REDIRECT_S = 15.0  # a click on the text box this soon after the mouse paused a task means "change it"
NO_APP = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


class Link(QObject):
    """WebSocket client to the engine. Messages arrive on the Qt thread through ``received``."""

    received = Signal(object)
    lost = Signal()

    def __init__(self, port: int, token: str) -> None:
        super().__init__()
        self._socket: ClientConnection = connect(
            f"ws://127.0.0.1:{port}/v1", additional_headers={"Authorization": f"Bearer {token}"}, proxy=None
        )
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        with contextlib.suppress(ConnectionClosed, OSError):
            for raw in self._socket:
                with contextlib.suppress(ValueError):
                    self.received.emit(p.decode(raw))
        self.lost.emit()

    def send(self, body: p.messages.Body) -> None:
        with contextlib.suppress(ConnectionClosed, OSError):
            self._socket.send(p.encode(body))

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._socket.close()


class Worker:
    """One background thread for all UI Automation and input work, so the UI never blocks."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[Callable[[LiveUia], None] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            uia = LiveUia(auto)
            while (job := self._jobs.get()) is not None:
                try:
                    job(uia)
                finally:
                    self._jobs.task_done()

    @property
    def busy(self) -> bool:
        return self._jobs.unfinished_tasks > 0

    def submit(self, job: Callable[[LiveUia], None]) -> None:
        self._jobs.put(job)

    def close(self) -> None:
        self._jobs.put(None)


class Controller(QObject):
    guard_paused = Signal(str)
    guard_died = Signal()
    # run id, Command, status, detail, output, and the screen check that refused it
    executed = Signal(int, object, str, str, str, str)
    snapshot_ready = Signal(int, object, str)  # run id, UiaSnapshot or None, error
    progressed = Signal(int, str)  # run id, what a long command is doing
    undone = Signal(int, str)  # run id, what to tell the user about an undo

    def __init__(self, app: QApplication, args: argparse.Namespace, link: Link, audit: AuditLog) -> None:
        super().__init__()
        self.app, self.args, self.link, self.audit = app, args, link, audit
        self.drive = args.mode == "drive"
        self.apps: tuple[str, ...] = tuple(args.allow) or allowlist.DEFAULT_APPS
        self.target: allowlist.TargetWindow | None = None
        self.run_id = 0  # bumped by every stop or new task; late results from an older run are dropped
        self.running = False
        self.starting = False  # a task was accepted and begins after SETTLE_MS
        self.task = ""
        self.paused_at = -REDIRECT_S  # when the user's mouse last paused a task
        self.follow_up = False  # the next thing typed adds to the paused task instead of replacing it
        self.spoken = False  # the current task came from the microphone
        self.pending: dict[str, p.Command] = {}
        self.last_say = ""
        self.last_own = False  # the engine wrote last_say itself, not the model
        self.asking = False  # what is running is a question, not a task
        self.receipts = Receipts()  # what really happened to each command of this task
        self.readout = Readout(SapiSpeaker())
        self.mouse_only: set[tuple[int, ...]] = (
            set()
        )  # controls of this task that Background mode leaves alone
        self.screen_changed = 0  # steps in a row refused because the screen was not as looked at
        self.unsure = journal.Unsure.load(audit.path.parent)  # sent, perhaps not done (S4)
        for name in self.unsure.unread:  # their unfinished steps are forgotten: say so
            audit.write("journal.unreadable", "agent", file=name)
        self.snapshot: p.UiaSnapshot = NO_APP
        self.spent = ""  # the snapshot a command has already been taken from: one look, one command
        self.spent_cid = ""
        self.card: Approval | None = None  # the command on the Confirm card, until the card is answered
        self.tainted = False  # this task has read outside text: tools and risky typing now ask (INV-7)
        self.paged = False  # this task worked in a browser, mail or chat window: tools now ask (INV-7)
        self.saw_page = False  # a page was looked at: its text may be carried into the next app
        self.acted = False  # a step of this task has acted in a window or opened one
        self.before_open = 0  # the window in front when open_app was sent
        self.settings: SettingsDialog | None = None  # the open Settings window
        self.undo: tuple[str, Change] | None = None  # the undo on the Confirm card: card id, what it restores
        self.restart = False  # settings changed: start a new Updraft once this one has shut down
        self.workspace = Path(args.workspace).resolve()
        self.worker = Worker()
        self.shell = OverlayShell(app, on_blocked=lambda reason: None)
        self.guard = GuardClient(self.guard_paused.emit, self.guard_died.emit)

        self.guard_paused.connect(self.on_guard_paused)
        self.guard_died.connect(self.on_guard_died)
        self.executed.connect(self.on_executed)
        self.snapshot_ready.connect(self.on_snapshot)
        self.progressed.connect(self.on_progress)
        self.undone.connect(self.on_undone)
        link.received.connect(self.on_message)
        link.lost.connect(self.on_engine_lost)
        self.shell.command_submitted.connect(self.on_task)
        self.shell.stop_requested.connect(lambda: self.interrupt("stop_button", "Stopped."))
        self.shell.blocked.connect(self.on_blocked)
        self.shell.review_confirmed.connect(self.on_confirmed)
        self.shell.review_cancelled.connect(self.on_cancelled)
        self.shell.bar.input.installEventFilter(self)
        with contextlib.suppress(TypeError, RuntimeError):
            self.shell.bar.minimize_requested.connect(self.on_close_requested)

        recorder: Recorder = WavFile(Path(args.voice_file)) if args.voice_file else Microphone()
        self.voice = Voice(self, recorder, audit)
        self.shell.stop_requested.connect(self.voice.cancel)
        self.shell.bar.mic.toggled.connect(self.on_mic)
        self.hotkey = Hotkey()
        self.hotkey.pressed.connect(self.on_talk_key)
        self.hotkey.released.connect(self.voice.on_release)
        self.tray = Tray(self.show_for_typing, self.open_settings, self.quit, self.hotkey.name)

        self.tracker = QTimer(self)
        self.tracker.setInterval(250)
        self.tracker.timeout.connect(self.track)
        self.tracker.start()

    # ---- what voice and the tray need (see updraft_host.voice.Host) -----------------------------------

    def review_pending(self) -> bool:
        return self.shell.activity is Activity.AWAITING_REVIEW

    def send(self, body: p.messages.Body) -> None:
        self.link.send(body)

    def spoken_task(self, text: str) -> None:
        self.on_task(text, source="voice")
        self.message(f'You said: "{text}"', log=False)

    def show_listening(self, state: str) -> None:
        bar = self.shell.bar
        bar.mic.blockSignals(True)
        bar.mic.setChecked(state == "listening")
        bar.mic.blockSignals(False)
        if state == "off":
            if bar.state in (BarState.LISTENING, BarState.THINKING):
                paused = self.shell.activity is Activity.PAUSED
                bar.set_state(BarState.PAUSED if paused else BarState.IDLE)
            return
        self.ensure_bar()
        bar.set_answer("")
        bar.set_state(BarState.LISTENING if state == "listening" else BarState.THINKING)

    def ensure_bar(self) -> bool:
        try:
            if self.shell.is_blocked:
                self.shell.recover()
            if not self.shell.bar.isVisible():
                self.shell.show_bar()
        except ShellError as exc:
            print(f"updraft: the bar cannot be shown: {exc}", flush=True)
            return False
        return True

    def show_for_typing(self) -> None:
        if not self.ensure_bar() or self.running or self.review_pending():
            return
        with contextlib.suppress(ShellError):
            self.shell.focus_bar()

    def on_talk_key(self) -> None:
        self.readout.stop()  # before the microphone opens, so it does not hear us
        if self.settings is None:  # no recording while the Settings window is open
            if (
                self.running
            ):  # the guard only watches around clicks and typing now, so a running tool is stopped here
                self.on_guard_paused("keyboard")
            self.voice.on_press()

    def on_mic(self, checked: bool) -> None:
        if checked:
            self.readout.stop()
        if checked and self.settings is not None:
            self.show_listening("off")
        elif checked:
            self.voice.start()
        else:
            self.voice.finish()

    def open_settings(self) -> None:
        if self.running or self.starting or self.review_pending():
            if self.ensure_bar():
                self.message("Stop the current task first, then open Settings.")
            return
        if self.settings is None:
            self.voice.cancel()
            self.settings = SettingsDialog(hotkey=self.hotkey.name)
            self.settings.finished.connect(self.on_settings_closed)
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def on_settings_closed(self, _result: int) -> None:
        dialog, self.settings = self.settings, None
        if dialog is None:
            return
        dialog.deleteLater()
        if dialog.changed:  # the key and the mode are read at startup
            mode, source = preferences.load().mode, keys.current()[1].value
            self.audit.write("settings.changed", "user", mode=mode, key_source=source)
            self.restart = True
            self.app.exit(0)

    def quit(self) -> None:
        # exit(), here and elsewhere: quit() first asks every window to close, and the bar refuses.
        if self.running:
            self.interrupt("stop_button", "Stopped.")
        self.app.exit(0)

    def message(self, text: str, *, log: bool = True) -> None:
        self.shell.bar.set_message(text)
        if log:  # what the user said out loud is shown, never logged
            print(f"updraft: {text}", flush=True)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            # The mouse pauses a running task by itself only around a click or a key; here it always does.
            if self.running and not self.review_pending():
                self.interrupt("mouse", "Paused. Type what to change, or continue.")
            if time.monotonic() - self.paused_at < REDIRECT_S:
                self.follow_up = True  # until something is typed, however often the box is clicked
            with contextlib.suppress(ShellError):
                self.shell.focus_bar()
        return False

    def track(self) -> None:
        if self.running:
            return
        window = allowlist.foreground_window()
        if window is None or window.pid == os.getpid() or allowlist.is_shell_window(window):
            return
        if allowlist.allowed(window, self.apps):
            self.target = window

    # ---- a task -------------------------------------------------------------------------------------

    def on_task(self, text: str, source: str = "typed") -> None:
        if self.running:
            return
        if self.settings is not None:  # nothing acts while the window that holds the key and the mode is open
            self.message("Close Settings first.")
            return
        if self.shell.is_blocked:
            try:
                self.shell.recover()
            except ShellError as exc:
                self.message(f"I cannot start safely: {exc}")
                return
        if not self.ensure_bar():  # Stop must be on screen before anything runs
            return
        self.readout.stop()
        if source == "typed":
            self.voice.cancel()
        if is_undo(text):  # never sent to the engine; a paused task stays as it was
            self.offer_undo()
            return
        self.run_id += 1
        word = text.strip().strip(".!").lower()
        resume = source == "typed" and word in {"continue", "resume"} and bool(self.task)  # never by voice
        # A question about Updraft, the time or the date, or a change to what is remembered, is not a task and
        # changes nothing about the paused one (the engine agrees).
        self.asking = is_question(text) or is_memory_edit(text, lambda: self.memory_facts())
        follow_up = self.follow_up and source == "typed" and bool(self.task) and not resume
        follow_up = follow_up and not self.asking
        self.follow_up, self.paused_at = False, -REDIRECT_S
        if follow_up:  # adds to the task: what it has read and done still counts (INV-7)
            self.task = f"{self.task}\n{text}"
        elif not resume and not self.asking:
            self.task, self.tainted, self.spoken = text, False, source == "voice"
            self.paged = self.acted = self.saw_page = False
            self.receipts = Receipts()
            self.readout.new_task()
            self.mouse_only.clear()  # runtime ids can be used again
            self.unsure.new_task()
        self.screen_changed = 0
        self.last_say, self.last_own = "", False
        target = self.target
        self.audit.write(
            "task", "user", app=target.process if target else None, mode=self.args.mode, source=source
        )
        if target is not None:
            allowlist.bring_to_front(target.hwnd)
        self.shell.bar.set_answer("")
        self.shell.release_bar_focus()
        self.message("Starting...")
        run = self.run_id
        self.starting = True
        QTimer.singleShot(SETTLE_MS, lambda: self.begin(run, text, source, follow_up=follow_up))

    def memory_facts(self) -> list[str]:
        """The engine's memory file, read only to tell "forget my birthday" from a task."""
        path = self.audit.path.parent.parent / "updraft-memory.md"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        return [line[2:].strip() for line in lines if line.startswith("- ")]

    def begin(self, run: int, text: str, source: str, *, follow_up: bool = False) -> None:
        if run != self.run_id:
            return
        self.starting = False
        try:
            if self.drive:
                self.shell.start_session()
                # Clears the guard's pause event, so tools may run, but does not watch the user's input: that
                # starts only around a click or a keystroke (execute). Esc twice and Stop work throughout.
                self.guard.arm()
                self.guard.disarm()
                self.shell.cursor.set_state(CursorState.WORKING)
        except (ShellError, GuardError) as exc:
            self.shell.end_session()
            self.message(f"I cannot start safely: {exc}")
            self.finish_exit(failed=True)
            return
        self.running = True
        self.pending = {}
        self.snapshot, self.card = NO_APP, None  # a command planned for the last task finds nothing to act on
        self.link.send(p.TextInput(text=text, source=source, follow_up=follow_up))  # type: ignore[arg-type]
        self.take_snapshot()

    # ---- undo ---------------------------------------------------------------------------------------

    def offer_undo(self) -> None:
        """Show the latest replaced file on a Confirm card. Nothing is restored without that click (INV-5)."""
        if getattr(self.worker, "busy", False):  # a stopped write may still be noting its copy
            self.message("The last step is still finishing. Type undo again in a moment.")
            return
        runner = self.tools()
        try:
            change = runner.last_change()
        except OSError as exc:
            self.audit.write("undo.refused", "agent", detail=type(exc).__name__)
            self.message("I cannot read the list of what can be undone, so I changed nothing.")
            return
        if change is None:
            self.message("There is nothing to undo.")
            return
        if problem := runner.why_not_restore(change):
            self.audit.write("undo.refused", "agent", detail=redact(problem)[:300])
            self.message(f"I did not undo that: {problem}.")
            return
        if not self.drive:
            self.message(f"Watch-only. I would put back the earlier version of {change.original}.")
            return
        try:
            self.shell.start_session()
            self.guard.arm()  # clears the pause event, as for any task
            self.guard.disarm()  # the user needs the mouse to answer
        except (ShellError, GuardError) as exc:
            self.shell.end_session()
            self.message(f"I cannot start safely: {exc}")
            return
        self.run_id += 1
        self.running = True
        cid = f"undo-{uuid.uuid4().hex}"
        self.undo = (cid, change)
        self.audit.write("review.shown", "agent", cid=cid)
        when = f"\nSaved {change.saved}" if change.saved else ""
        self.shell.request_review(
            f"Undo: put back the earlier version of this file?\n{change.original}{when}",
            cid,
            seconds=REVIEW_S,
            reason="It replaces the file. What is there now is saved first, so undo again brings it back.",
        )

    def run_undo(self, change: Change) -> None:
        run = self.run_id
        gate = self.shell.dispatch_gate()

        def job(uia: LiveUia) -> None:
            if run != self.run_id:
                return
            status, detail = "ok", ""
            try:
                runner = self.tools(gate.check_running)
                saved = runner.restore(change)
            except (OSError, Precondition, DispatchRefused) as exc:
                status, detail = "error", str(exc)
                said = f"I did not undo that: {exc}"
            else:
                latest = None
                with contextlib.suppress(OSError):
                    latest = runner.last_change()
                if not saved:
                    again = ""
                elif latest and latest.copy == saved:
                    again = " Type undo to switch back."
                else:
                    again = f" The version it replaced is saved at {saved}."
                said = f"Put back the earlier version of {change.original}.{again}"
            self.audit.write("undo", "user", path=str(change.original), status=status, detail=detail[:300])
            self.undone.emit(run, said)

        self.worker.submit(job)

    def on_undone(self, run: int, said: str) -> None:
        if run == self.run_id and self.running:
            self.end_undo(said)

    def end_undo(self, said: str) -> None:
        self.run_id += 1
        self.running = False
        self.undo = None
        self.guard.disarm()
        self.shell.end_session()
        self.message(said)

    def take_snapshot(self) -> None:
        if not self.running:
            return
        run, target = self.run_id, self.target

        def others(current: int) -> list[p.OpenWindow]:
            try:
                return windows.open_windows(self.apps, current)
            except Exception as exc:  # the task can go on without the list
                self.audit.write("windows.unreadable", "agent", detail=type(exc).__name__)
                return []

        def job(uia: LiveUia) -> None:
            if target is None:
                self.snapshot_ready.emit(run, NO_APP.model_copy(update={"windows": others(0)}), "")
                return
            window = target
            front = allowlist.foreground_window()
            if front is not None and front.pid == target.pid:
                window = front  # a dialog of the same app is what should be planned against
            if allowlist.is_control_panel(window):  # the folder window may have gone there since
                self.snapshot_ready.emit(run, NO_APP.model_copy(update={"windows": others(window.hwnd)}), "")
                return
            try:
                snap = uia.snapshot(window.hwnd, window.title, window.process)
            except Exception as exc:
                self.snapshot_ready.emit(run, None, f"{type(exc).__name__}: {exc}")
                return
            snap = snap.model_copy(update={"windows": others(window.hwnd)})
            self.snapshot_ready.emit(run, snap, "")

        self.worker.submit(job)

    def on_snapshot(self, run: int, snapshot: Any, error: str) -> None:
        if run != self.run_id or not self.running:
            return
        if snapshot is None:  # the app was closed: there is nothing to click, but the tools still work
            self.audit.write("target.lost", "agent", detail=error)
            self.target, snapshot = None, NO_APP
        if not snapshot.id:  # no app: still its own look, so each command says which one it was planned from
            snapshot = snapshot.model_copy(update={"id": uuid.uuid4().hex})
        if not snapshot.window.hwnd and not snapshot.windows:  # so another window can still be chosen
            with contextlib.suppress(OSError):
                snapshot = snapshot.model_copy(update={"windows": windows.open_windows(self.apps, 0)})
        snapshot = snapshot.model_copy(update={"unsure": self.unsure.lines()})  # the planner looks first
        self.snapshot = snapshot
        in_page = snapshot.window.process.lower() in rules.PAGE_APPS
        if (self.acted and in_page) or (self.saw_page and not in_page):
            self.paged = True  # the engine may now carry that page's text along (INV-4)
        self.saw_page = self.saw_page or in_page
        self.link.send(snapshot)

    # ---- messages from the engine -------------------------------------------------------------------

    def on_message(self, body: Any) -> None:
        if isinstance(body, p.Transcript):  # arrives while nothing is running
            self.voice.on_transcript(body)
            return
        if not self.running:
            return
        match body:
            case p.Say(text=text, own=own):
                self.last_say, self.last_own = text, own
                self.message(text)
            case p.Actions(commands=commands):
                for command in commands[:1]:
                    self.on_command(command)
            case p.State(state="Done", failed=failed):
                self.complete(failed=failed)
            case _:
                # Including confirm.request: whether to ask, and what the card says, is decided here.
                pass

    def check(self, command: p.Command) -> tuple[p.Command, str]:
        """The host's own verdict (INV-4). The engine's can make it stricter, never looser."""
        typed = "" if self.spoken else self.task  # a transcript never counts as something the user typed
        tainted = self.tainted or (self.paged and rules.asks_after_a_page(command, typed))
        review = rules.review(command, self.snapshot, typed, tainted=tainted)
        verdict = rules.stricter(command.verdict, review.command.verdict)
        reason = review.reason
        if command.kind in TOOL_KINDS and verdict == "allow":
            extra = self.tools().needs_review(command)
            if extra:
                verdict, reason = "confirm", extra
        if verdict != "deny" and not journal.safe_to_repeat(command):
            if self.unsure.has(journal.fingerprint(command, self.snapshot)):
                reason = journal.REASON if verdict == "allow" else f"{journal.REASON}; {reason}"
                verdict = "confirm"
        return review.command.model_copy(update={"verdict": verdict}), reason

    def stale(self, proposed: p.Command) -> bool:
        """True if ``proposed`` must not be looked at: it repeats a command already taken from this look, or
        it acts on a control of a look that is no longer the latest one."""
        if proposed.observation and proposed.observation == self.spent:
            self.audit.write("command.repeated", "agent", cid=proposed.cid, kind=proposed.kind)
            if proposed.cid != self.spent_cid:  # another command from a used look: the engine awaits it
                self.answer_refused(proposed.cid, "one look at the screen is good for one action")
            return True
        if proposed.kind in TOOL_KINDS or proposed.observation == self.snapshot.id:
            return False
        self.audit.write("command.stale", "agent", cid=proposed.cid, kind=proposed.kind)
        self.answer_refused(proposed.cid, "it was planned from an older look at the screen")
        return True

    def answer_refused(self, cid: str, why: str) -> None:
        """Say why ``cid`` will not run, so the engine does not wait for it, and look again."""
        if cid in self.pending:
            return  # that command is still on its way
        self.link.send(p.ActionResult(ref=cid, status="precondition_failed", error=why))
        if not self.pending:
            self.take_snapshot()

    def on_command(self, proposed: p.Command) -> None:
        if proposed.verdict != "deny" and self.stale(proposed):
            return
        command, reason = self.check(proposed)
        self.audit.write(
            "verdict",
            "agent",
            cid=command.cid,
            kind=command.kind,
            verdict=command.verdict,
            reason=redact(reason)[:300],  # it can quote what a page calls a control
        )
        self.receipts.add(command, self.snapshot)
        self.readout.keep_private(command.args)
        if proposed.verdict == "deny":
            self.receipts.settle(command.cid, Outcome.REFUSED)
            return  # the engine only reported it for the log and is already planning something else
        self.spent, self.spent_cid = proposed.observation, proposed.cid
        summary = rules.describe(command, self.snapshot)
        why = ""  # kept apart from the summary, so nothing in a command can pass itself off as the reason
        repeat = reason.startswith(journal.REASON)  # said on the card of any command, clicks included
        if command.verdict == "confirm" and (command.kind in TOOL_KINDS or repeat):
            why = f"Why I am asking: {reason}."
            path = str(command.args.get("path") or "")
            if path:
                with contextlib.suppress(OSError, ValueError):
                    why += f"\nLocation: {self.tools().resolve(path)}"
            line = str(command.args.get("command") or "")
            if command.kind == "shell" and (moved := self.tools().left_behind(line)):
                why += f"\nThis uses the old {' and '.join(moved)} folder, not the one OneDrive shows you."
            if command.kind == "shell" and (located := self.tools().located(line)) != line:
                why += "\nRuns as: " + " \u21b5 ".join(
                    located.splitlines()
                )  # one line: it is not our own words
        if not self.drive:
            note = " (needs your OK)" if command.verdict == "confirm" else ""
            text = " ".join(f"{summary[:600]} {why}".split())
            self.receipts.settle(command.cid, Outcome.NOT_RUN)
            self.interrupt("stop_button", f"Watch-only. Next I would: {text}{note}", failed=False)
            self.show_where(command)
            return
        if command.verdict == "deny":
            self.receipts.settle(command.cid, Outcome.REFUSED)
            self.interrupt("stop_button", f"I stopped: {reason}")
            return
        self.pending[command.cid] = command
        if command.verdict == "allow":
            self.execute(command)
            return
        self.guard.disarm()  # the user needs the mouse to answer
        self.audit.write("review.shown", "agent", cid=command.cid)
        seconds = REVIEW_S
        self.card = Approval(command)
        self.shell.request_review(summary, command.cid, seconds=seconds, reason=why)
        if self.card is not None:  # still waiting for an answer: say the card's title, never its contents
            self.readout.say(PillStrings().for_kind(split_summary(summary).kind)[0])

    def bring_back(self, check: Callable[[], None]) -> bool:
        """Bring an open Calculator to the front. False if there is none, or Windows refuses."""
        found = windows.open_windows(self.apps, 0)
        calculator = next((w for w in found if w.process.lower() == "calculatorapp.exe"), None)
        return calculator is not None and windows.focus(calculator.hwnd, check)

    def may_switch(self, chosen: p.OpenWindow) -> bool:
        """Whether that handle still is a window of the same app, and one we may act in."""
        pid = allowlist.window_pid(chosen.hwnd)  # Windows reuses handles
        if pid is None or pid == os.getpid() or allowlist.process_name(pid) != chosen.process:
            return False
        title = allowlist.window_title(chosen.hwnd)
        return allowlist.allowed(allowlist.TargetWindow(chosen.hwnd, pid, title, chosen.process), self.apps)

    def tools(
        self,
        check_running: Callable[[], None] = lambda: None,
        progress: Callable[[str], None] = lambda _: None,
    ) -> ToolRunner:
        return ToolRunner(self.workspace, check_running, progress=progress)

    def on_progress(self, run: int, line: str) -> None:
        if run == self.run_id and self.running:  # a command's output: shown, never logged
            self.message(line, log=False)

    def show_where(self, command: p.Command) -> None:
        """Watch-only: fly the companion cursor to the control the next step would use, and touch nothing."""
        element = next((e for e in self.snapshot.elements if e.eid == command.target), None)
        if element is not None:
            left, top, right, bottom = element.bounds
            self.shell.cursor.point_at((left + right) // 2, (top + bottom) // 2)

    def execute(
        self,
        command: p.Command,
        *,
        approval: Approval | None = None,
        waited: int = 0,
        run_id: int | None = None,
    ) -> None:
        if run_id is not None and (run_id != self.run_id or not self.running):
            return  # stopped or replaced while waiting for the user's hands: never re-arm after Stop
        if command.kind not in TOOL_KINDS:
            if (
                idle_ms() < IDLE_MS
            ):  # the user is on the mouse or keyboard right now: do not click into their hands
                if waited >= 8:
                    self.interrupt(
                        "mouse", "You are using the mouse or keyboard, so I stopped. Type continue."
                    )
                else:
                    again = functools.partial(
                        self.execute, command, approval=approval, waited=waited + 1, run_id=self.run_id
                    )
                    QTimer.singleShot(250, again)
                return
            try:
                self.guard.arm()  # until the result comes back, the user's own input pauses us (INV-1)
            except GuardError as exc:
                self.interrupt("stop_button", str(exc))
                return
        run, target = self.run_id, self.target
        if command.kind in (
            "open_app",
            "compose_email",
        ):  # what was in front before: the new window must differ from it
            front = allowlist.foreground_window()
            self.before_open = front.hwnd if front else 0
        # Only Calculator: another app's open window can hold unsaved work.
        reuse = (
            command.kind == "open_app"
            and str(command.args.get("app", "")).lower() == "calculator"
            and re.search(r"\b(new|another|second|two)\b", self.task, re.IGNORECASE) is None
        )
        if reuse:
            self.before_open = 0  # it may be the window in front already
        gate = self.shell.dispatch_gate()
        chosen = next((w for w in self.snapshot.windows if w.wid == command.target), None)
        audit, unsure = self.audit, self.unsure
        mark = journal.fingerprint(command, self.snapshot)
        what = describe_step(command, self.snapshot)
        repeatable = journal.safe_to_repeat(command)
        dispatch_id = uuid.uuid4().hex

        def job(uia: LiveUia) -> None:
            element = None
            status, detail, output, changed = "ok", "", "", ""
            sent = False
            hands: Executor | None = None
            runner: ToolRunner | None = None
            try:
                if run != self.run_id:
                    raise DispatchRefused("stale", "the task was stopped")
                approved = approval is not None and approval.take(command)
                if approval is not None and not approved:
                    raise DispatchRefused("approval_spent", "that approval was already used (INV-5)")

                # Written before anything runs: a command with no result after this may have had its effect.
                # A failed write raises here, so nothing runs without its record.
                def record() -> None:
                    nonlocal sent
                    # Only a step that must not be blindly repeated has to be found again after a restart.
                    again = {} if repeatable else {"fingerprint": mark, "description": what}
                    audit.write(
                        "dispatch",
                        "agent",
                        cid=command.cid,
                        kind=command.kind,
                        dispatch_id=dispatch_id,
                        **again,
                    )
                    sent = True
                    unsure.sent((run, command.cid), mark, what, repeatable=repeatable)

                if command.kind in TOOL_KINDS:
                    report = functools.partial(self.progressed.emit, run)
                    runner = self.tools(gate.check_running, report)
                    record()
                    if reuse and self.bring_back(gate.check_running):
                        output = "calculator was already open, so I used it. It may show earlier work"
                    else:
                        output = runner.run(command, approved=approved)
                elif command.kind == "switch_window":
                    gate.check_running()
                    if chosen is None or not self.may_switch(chosen):
                        raise Precondition("that window is gone")
                    record()
                    if not windows.focus(chosen.hwnd, gate.check_running):
                        raise Precondition("Windows did not let me bring that window to the front")
                elif target is None:
                    raise Precondition("no app is open for clicking or typing")
                else:
                    # Here, after any card and any wait: is this still what was looked at?
                    front = allowlist.foreground_window()
                    if front is not None and allowlist.is_control_panel(front):
                        raise Precondition("that window now shows Control Panel, which is off limits")
                    element = uia.recheck(command, target.pid, front, allowlist.window_pid)
                    drop = None
                    if command.kind == "drag":  # the other end has to be as it was too
                        end = command.model_copy(update={"target": str(command.args.get("to", ""))})
                        drop = uia.recheck(end, target.pid, front, allowlist.window_pid)
                    record()
                    hands = Executor(
                        gate,
                        target.pid,
                        uia.focus_is_password,
                        glide_ms=glide.GLIDE_MS,
                        announce=self.shell.cursor.follow,  # thread-safe: the cursor flies along (R4)
                        background=Background(uia.runtime_id, mouse_only=self.mouse_only),
                        root_at=winapi.root_window_at,
                    )
                    hands.run(command, element, approved=approved, drop=drop)
            except Unfinished as exc:  # it started and was cut off: not the same as having failed
                status, detail = "precondition_failed", f"{journal.UNFINISHED}{exc}"
            except ScreenChanged as exc:
                status, detail, changed = "precondition_failed", str(exc), str(exc)
            except Precondition as exc:
                status, detail = "precondition_failed", str(exc)
            except DispatchRefused as exc:
                status, detail = "blocked", f"{exc.code}: {exc}"
            except Exception as exc:
                status, detail = "error", f"{type(exc).__name__}: {exc}"
            record_of: dict[str, object] = {}
            if sent:
                # Only a clear "nothing went out" counts: with any doubt the step stays unknown.
                nothing = status != "ok" and (
                    getattr(hands, "sent_input", None) is False or getattr(runner, "started", None) is False
                )
                if nothing:
                    lost = unsure.unsent((run, command.cid))
                else:
                    lost = journal.unknown(status, detail, heard=run == self.run_id and self.running)
                record_of = {"dispatch_id": dispatch_id, "unknown": lost}
            audit.command(command, element, status, detail, **record_of)
            self.executed.emit(run, command, status, detail, output, changed)

        self.acted = self.acted or rules.works_in_an_app(command)
        self.receipts.dispatched(command.cid)
        self.worker.submit(job)

    def on_executed(
        self, run: int, command: Any, status: str, detail: str, output: str, changed: str = ""
    ) -> None:
        heard = run == self.run_id and self.running
        # Before a late result is dropped: it can still show that a stopped command never happened.
        lost = self.unsure.ended((run, command.cid), status, detail, heard=heard)
        if not heard:
            return
        self.pending.pop(command.cid, None)
        outcome = outcome_of(status, detail)
        if lost and outcome is Outcome.FAILED:
            outcome = Outcome.UNFINISHED
        self.receipts.settle(command.cid, outcome)
        if command.kind not in TOOL_KINDS:
            self.guard.disarm()
        if rules.taints(command.kind, command.args) and status in ("ok", "precondition_failed"):
            self.tainted = True  # a web page or a command's output is now in the planner's context
        self.link.send(
            p.ActionResult(ref=command.cid, status=status, error=detail or None, output=output or None)  # type: ignore[arg-type]
        )
        if status in ("blocked", "error"):
            self.interrupt("stop_button", f"I stopped: {detail}")
            return
        self.screen_changed = self.screen_changed + 1 if changed else 0
        if self.screen_changed >= MAX_SCREEN_CHANGED:
            self.interrupt(
                "stop_button",
                f"I stopped: {MAX_SCREEN_CHANGED} times in a row I did not do the step, because {changed}.",
            )
            return
        if command.kind == "switch_window" and status == "ok":
            front = allowlist.foreground_window()  # something else may have come up in the meantime
            wanted = next((w.hwnd for w in self.snapshot.windows if w.wid == command.target), 0)
            same = front is not None and front.hwnd == wanted and allowlist.allowed(front, self.apps)
            self.target = front if same else None
        opened = command.kind in ("open_app", "compose_email") and status == "ok"

        before = self.before_open

        def look(tries: int = 0) -> None:
            if run != self.run_id or not self.running:
                return
            if opened:  # plan against what just opened, waiting for it to come up
                window = allowlist.foreground_window()
                app = str(command.args.get("app", "chrome"))
                found = (
                    window is not None
                    and window.pid != os.getpid()
                    and allowlist.is_opened_window(window, app, before, self.apps)
                )
                if not found and tries < OPEN_RETRIES:
                    QTimer.singleShot(OPEN_RETRY_MS, functools.partial(look, tries + 1))
                    return
                self.target = window if found else None  # never keep typing into the old window
            self.take_snapshot()

        QTimer.singleShot(AFTER_OPEN_MS if opened else AFTER_ACTION_MS, look)

    # ---- review -------------------------------------------------------------------------------------

    def on_confirmed(self, cid: str) -> None:
        if self.undo is not None:
            shown, change = self.undo
            if shown == cid and self.running:
                self.undo = None  # a card is answered once
                self.audit.write("review.approved", "user", cid=cid)
                self.run_undo(change)
            return
        approval = self.card
        if approval is None or approval.command.cid != cid or not self.running:
            return
        self.card = None  # a card is answered once
        self.readout.stop()
        command = approval.command
        self.audit.write("review.approved", "user", cid=cid)
        self.link.send(p.ConfirmReply(ref=cid, decision="approve"))
        run = self.run_id

        def go() -> None:
            if run != self.run_id or not self.running:
                return
            if command.kind not in TOOL_KINDS and self.target is not None:
                front = allowlist.foreground_window()
                if front is None or front.pid != self.target.pid:  # back to the window that was looked at
                    looked = self.snapshot.window.hwnd  # Windows reuses handles: check the owner
                    still = bool(looked) and allowlist.window_pid(looked) == self.target.pid
                    allowlist.bring_to_front(looked if still else self.target.hwnd)
            self.execute(command, approval=approval)

        QTimer.singleShot(SETTLE_MS, go)

    def on_cancelled(self, cid: str, reason: str) -> None:
        self.audit.write("review.cancelled", "user" if reason == "user" else "agent", cid=cid, reason=reason)
        if self.undo is not None and self.undo[0] == cid:
            self.end_undo("Cancelled. Nothing changed.")
            return
        if cid not in self.pending or not self.running:
            return
        self.pending.pop(cid, None)
        self.card = None
        outcomes = {"user": Outcome.DECLINED, "timeout": Outcome.UNANSWERED}
        self.receipts.settle(cid, outcomes.get(reason, Outcome.NOT_RUN))
        self.link.send(p.ConfirmReply(ref=cid, decision="timeout" if reason == "timeout" else "cancel"))
        why = (
            "No answer, so I did not do it."
            if reason == "timeout"
            else "Cancelled. I did not do that. Type what to do instead."
        )
        self.interrupt("stop_button", why)
        if reason == "user":  # "no, do it this way" typed next adds to the task
            self.paused_at = time.monotonic()

    # ---- ending -------------------------------------------------------------------------------------

    def complete(self, *, failed: bool = False) -> None:
        self.run_id += 1
        self.running = False
        self.pending, self.card = {}, None
        self.guard.disarm()
        self.shell.end_session()
        if self.asking:  # only the answer: the paused task's receipts are not this question's
            self.shell.cursor.set_state(CursorState.DONE)
            self.shell.bar.set_answer(self.last_say)
            self.message("Done.")
            self.audit.write("task.done", "agent", failed=False)
            self.readout.say(self.last_say)
            self.finish_exit(failed=False)
            return
        self.receipts.close()
        troubled = self.receipts.troubled
        ended = "Finished, but not every step succeeded." if troubled else "Done."
        if failed:
            ended = "I could not finish that."
        answer = self.receipts.answer(self.last_say, own=self.last_own)
        said = answer.split(HEADING)[0].strip() or ended  # the step list is for reading, not hearing
        if failed and not troubled and said != ended:
            said = f"{ended} {said}"
        failed = failed or troubled
        self.audit.write("task.done", "agent", failed=failed)
        self.shell.cursor.set_state(CursorState.ERROR if failed else CursorState.DONE)
        self.shell.bar.set_answer(answer)
        self.message(ended)
        self.readout.say(said)
        print(f"updraft: {self.last_say}", flush=True)
        self.finish_exit(failed=failed)

    def interrupt(self, kind: str, text: str, *, failed: bool = True) -> None:
        if kind != "mouse":  # after Stop or Esc twice, what is typed next is a new task
            self.paused_at, self.follow_up = -REDIRECT_S, False
        self.readout.stop()
        was_running = self.running
        if was_running and kind == "mouse":
            self.paused_at = time.monotonic()
        self.run_id += 1
        self.starting = False
        self.running = False  # before anything that can re-enter through a signal
        self.pending, self.card = {}, None
        self.undo = None
        winapi.set_pause_event()
        self.guard.disarm()
        self.unsure.stop()  # what was sent and has no result yet may or may not have happened
        self.link.send(p.UserInterrupt(kind=kind, state="paused"))  # type: ignore[arg-type]
        self.shell.pause()
        self.shell.cursor.set_state(CursorState.PAUSED)
        self.message(text)
        if was_running:
            self.receipts.close()
            if self.receipts.worth_showing:
                self.shell.bar.set_answer(self.receipts.answer(""))
            self.audit.write(
                "interrupt",
                "user" if kind != "stop_button" else "agent",
                kind=kind,
                detail=redact(text)[:300],
            )
            self.finish_exit(failed=failed)

    def on_guard_paused(self, reason: str) -> None:
        if not self.running and reason != "esc_esc":
            return
        words = {
            "mouse": "you moved the mouse",
            "keyboard": "you pressed a key",
            "esc_esc": "you pressed Esc twice",
        }
        if reason == "hook_lost":
            self.interrupt("hotkey", "I can no longer see your mouse and keyboard, so I stopped. Restart me.")
            return
        kind = reason if reason in words else "hotkey"
        if reason == "esc_esc":
            self.voice.cancel()
        self.interrupt(kind, f"Paused because {words.get(reason, reason)}. Type continue to carry on.")
        self.voice.refresh()  # pressing the talk keys pauses a running task; keep showing "Listening"

    def on_guard_died(self) -> None:
        winapi.set_pause_event()
        self.interrupt(
            "stop_button", "The safety guard stopped running, so I stopped too. Please restart Updraft."
        )

    def on_blocked(self, reason: str) -> None:
        self.audit.write("overlay.blocked", "agent", reason=reason)
        self.interrupt("stop_button", f"Paused for safety: {reason}")

    def on_engine_lost(self) -> None:
        self.interrupt("stop_button", "I lost the connection to the planner. Please restart Updraft.")

    def on_close_requested(self) -> None:
        if self.running or self.review_pending():
            return
        self.voice.cancel()
        self.shell.end_session()
        self.shell.hide_bar()  # collapses to the orb: the way back is always on the screen (ADR 0012)

    def finish_exit(self, *, failed: bool) -> None:
        if self.args.exit_when_done:
            QTimer.singleShot(1500, lambda: self.app.exit(1 if failed else 0))

    def shutdown(self) -> None:
        self.running = False
        self.readout.stop()
        self.tracker.stop()
        self.voice.cancel()
        self.hotkey.close()
        self.tray.close()
        winapi.set_pause_event()
        self.shell.close()
        self.guard.close()
        self.link.close()
        self.worker.close()


def start_engine(token: str, key: str) -> tuple[subprocess.Popen[str], int]:
    env = {**keys.with_key(os.environ, key), "UPDRAFT_LAUNCH_TOKEN": token}
    process = subprocess.Popen(  # noqa: S603 - fixed argv, our own program
        launch.worker("engine"), env=env, stdout=subprocess.PIPE, text=True, creationflags=launch.flags()
    )
    assert process.stdout is not None
    found: queue.Queue[int] = queue.Queue()

    def read() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("UPDRAFT_ENGINE_PORT "):
                found.put(int(line.split()[1]))
        found.put(0)

    threading.Thread(target=read, daemon=True).start()
    try:
        port = found.get(timeout=30)
    except queue.Empty:
        port = 0
    if not port:
        process.kill()
        raise RuntimeError("the planner process did not start")
    return process, port


def start_fixture() -> subprocess.Popen[bytes]:
    script = Path(__file__).resolve().parents[1] / "fixture" / "app.py"
    return subprocess.Popen([sys.executable, str(script)])  # noqa: S603 - fixed argv, our own script


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="updraft", description="Updraft computer-use agent.")
    parser.add_argument(
        "--mode", choices=["watch", "drive"], default=None, help="default: as set in Settings"
    )
    parser.add_argument("--allow", action="append", default=[], help="an exe name it may act in; repeatable")
    parser.add_argument("--demo", action="store_true", help="open the fixture app as something to try it on")
    parser.add_argument("--task", default="", help="start this task straight away")
    parser.add_argument("--exit-when-done", action="store_true")
    parser.add_argument("--settings", action="store_true", help="open the Settings window")
    parser.add_argument("--voice-file", default="", help=argparse.SUPPRESS)  # tests: a wav, not the mic
    parser.add_argument(
        "--workspace",
        default=str(Path.home() / "UpdraftWorkspace"),
        help="the folder where Updraft creates files and runs terminal commands",
    )
    args = parser.parse_args(argv)

    keys.take_from_environment()  # before any child process exists (INV-9)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    instance = SingleInstance()
    if not instance.acquire():
        instance.ask(settings=args.settings)
        if args.task:
            print("Updraft is already running, so the task was not started.", file=sys.stderr)
            return 1
        return 0
    if not keys.current()[0]:  # first run
        SettingsDialog().exec()
        if not keys.current()[0]:
            instance.release()
            return 0
    if args.mode is None:
        args.mode = preferences.load().mode
    token = secrets.token_urlsafe(32)
    fixture = start_fixture() if args.demo else None
    engine: subprocess.Popen[str] | None = None
    controller: Controller | None = None
    try:
        engine, port = start_engine(token, keys.current()[0])
        link = Link(port, token)
        audit = AuditLog(Path.home() / ".updraft" / "audit")
        controller = Controller(app, args, link, audit)
        instance.listen(controller.show_for_typing, controller.open_settings)
        if args.settings:
            QTimer.singleShot(0, controller.open_settings)
        link.send(p.SessionStart(session_id=uuid.uuid4().hex, mode=args.mode))
        controller.shell.show_bar()
        controller.show_for_typing()  # at launch the box is ready: no click needed
        hotkey = controller.hotkey.name
        ready = (
            f"Hold {hotkey} and speak, or type here." if hotkey else "Click the box and tell me what to do."
        )
        hint = ready if controller.drive else "Watch-only: I will only suggest."
        controller.message(hint)
        if args.task:
            ctl, deadline = controller, time.monotonic() + 20

            def autostart() -> None:
                ctl.track()
                if ctl.target is not None or not args.demo:
                    ctl.on_task(args.task)
                elif time.monotonic() < deadline:
                    QTimer.singleShot(300, autostart)
                else:
                    ctl.message("No allowed app came to the front, so I did not start.")
                    app.exit(2)

            QTimer.singleShot(1500, autostart)
        return int(app.exec())
    except (RuntimeError, OSError) as exc:  # GuardError, ShellError and OverlayError are RuntimeErrors
        print(f"Updraft could not start: {exc}", file=sys.stderr)
        if launch.frozen():  # there is no console to read that in
            QMessageBox.critical(None, "Updraft", f"Updraft could not start: {exc}")
        return 1
    finally:
        if controller is not None:
            controller.shutdown()
        if engine is not None:
            engine.terminate()
        if fixture is not None:
            fixture.terminate()
        instance.release()
        if controller is not None and controller.restart:
            # Without --mode or --task: the new one takes its mode from Settings and repeats nothing.
            subprocess.Popen(  # noqa: S603 - our own program, fixed argv
                [*launch.app(), "--workspace", str(controller.workspace)],
                env={**keys.for_restart(os.environ), "PYINSTALLER_RESET_ENVIRONMENT": "1"},
            )


if __name__ == "__main__":
    sys.exit(main())
