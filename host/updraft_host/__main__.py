"""Updraft: the host process and entry point.

    python -m updraft_host                  # Watch-only: plans and shows the next step, touches nothing
    python -m updraft_host --mode drive     # acts, only inside allowlisted apps (ADR 0006)
    python -m updraft_host --demo           # also opens the fixture app to try it on

It starts the guard process and the engine process, shows the command bar, and connects them:
bar -> engine (task + UIA snapshot) -> engine plans and gates -> host re-checks and executes -> new snapshot.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import queue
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
from PySide6.QtWidgets import QApplication
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from updraft_host.audit import AuditLog
from updraft_host.guard.client import GuardClient, GuardError
from updraft_host.input import allowlist
from updraft_host.input.executor import Executor, Precondition
from updraft_host.input.gate import DispatchRefused
from updraft_host.overlay import winapi
from updraft_host.shell import OverlayShell, ShellError
from updraft_host.uia.live import LiveUia

SETTLE_MS = 800  # let the user's hand leave the mouse or keyboard before the guard starts watching
AFTER_ACTION_MS = 700  # let the app react before the next snapshot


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
                job(uia)

    def submit(self, job: Callable[[LiveUia], None]) -> None:
        self._jobs.put(job)

    def close(self) -> None:
        self._jobs.put(None)


class Controller(QObject):
    guard_paused = Signal(str)
    guard_died = Signal()
    executed = Signal(int, str, str, str)  # run id, cid, status, detail
    snapshot_ready = Signal(int, object, str)  # run id, UiaSnapshot or None, error

    def __init__(self, app: QApplication, args: argparse.Namespace, link: Link, audit: AuditLog) -> None:
        super().__init__()
        self.app, self.args, self.link, self.audit = app, args, link, audit
        self.drive = args.mode == "drive"
        self.apps: tuple[str, ...] = tuple(args.allow) or allowlist.DEFAULT_APPS
        self.target: allowlist.TargetWindow | None = None
        self.run_id = 0  # bumped by every stop or new task; late results from an older run are dropped
        self.running = False
        self.task = ""
        self.pending: dict[str, p.Command] = {}
        self.last_say = ""
        self.worker = Worker()
        self.shell = OverlayShell(app, on_blocked=lambda reason: None)
        self.guard = GuardClient(self.guard_paused.emit, self.guard_died.emit)

        self.guard_paused.connect(self.on_guard_paused)
        self.guard_died.connect(self.on_guard_died)
        self.executed.connect(self.on_executed)
        self.snapshot_ready.connect(self.on_snapshot)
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

        self.tracker = QTimer(self)
        self.tracker.setInterval(250)
        self.tracker.timeout.connect(self.track)
        self.tracker.start()

    def message(self, text: str) -> None:
        self.shell.bar.set_message(text)
        print(f"updraft: {text}", flush=True)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and not self.running:
            with contextlib.suppress(ShellError):
                self.shell.focus_bar()
        return False

    def track(self) -> None:
        if self.running:
            return
        window = allowlist.foreground_window()
        if window is not None and window.pid != os.getpid() and allowlist.allowed(window, self.apps):
            self.target = window

    # ---- a task -------------------------------------------------------------------------------------

    def on_task(self, text: str) -> None:
        if self.running:
            return
        target = self.target
        if target is None:
            names = ", ".join("the test app" if a == allowlist.FIXTURE else a for a in self.apps)
            self.message(f"Click into an app I may use first ({names}), then ask again.")
            return
        if self.shell.is_blocked:
            try:
                self.shell.recover()
            except ShellError as exc:
                self.message(f"I cannot start safely: {exc}")
                return
        self.run_id += 1
        resume = text.strip().lower() in {"continue", "resume"} and bool(self.task)
        if not resume:
            self.task = text
        self.audit.write("task", "user", app=target.process, mode=self.args.mode)
        allowlist.bring_to_front(target.hwnd)
        self.shell.release_bar_focus()
        self.message("Starting...")
        run = self.run_id
        QTimer.singleShot(SETTLE_MS, lambda: self.begin(run, text))

    def begin(self, run: int, text: str) -> None:
        if run != self.run_id:
            return
        try:
            if self.drive:
                self.shell.start_session()
                self.guard.arm()
        except (ShellError, GuardError) as exc:
            self.shell.end_session()
            self.message(f"I cannot start safely: {exc}")
            self.finish_exit(failed=True)
            return
        self.running = True
        self.pending = {}
        self.link.send(p.TextInput(text=text))
        self.take_snapshot()

    def take_snapshot(self) -> None:
        if not self.running or self.target is None:
            return
        run, target = self.run_id, self.target

        def job(uia: LiveUia) -> None:
            window = target
            front = allowlist.foreground_window()
            if front is not None and front.pid == target.pid:
                window = front  # a dialog of the same app is what should be planned against
            try:
                snap = uia.snapshot(window.hwnd, window.title, window.process)
            except Exception as exc:
                self.snapshot_ready.emit(run, None, f"{type(exc).__name__}: {exc}")
                return
            self.snapshot_ready.emit(run, snap, "")

        self.worker.submit(job)

    def on_snapshot(self, run: int, snapshot: Any, error: str) -> None:
        if run != self.run_id or not self.running:
            return
        if snapshot is None:
            self.interrupt("stop_button", f"I cannot read the app any more ({error}).")
            return
        self.link.send(snapshot)

    # ---- messages from the engine -------------------------------------------------------------------

    def on_message(self, body: Any) -> None:
        if not self.running:
            return
        match body:
            case p.Say(text=text):
                self.last_say = text
                self.message(text)
            case p.Actions(commands=commands):
                for command in commands[:1]:
                    self.audit.write(
                        "verdict", "agent", cid=command.cid, kind=command.kind, verdict=command.verdict
                    )
                    if not self.drive:
                        note = " (needs your OK)" if command.verdict == "confirm" else ""
                        self.interrupt(
                            "stop_button", f"Watch-only. Next I would: {self.last_say}{note}", failed=False
                        )
                        return
                    self.pending[command.cid] = command
                    if command.verdict == "allow":
                        self.execute(command)
            case p.ConfirmRequest(ref=ref, summary=summary, countdown_s=seconds):
                if ref in self.pending:
                    self.guard.disarm()  # the user needs the mouse to answer
                    self.audit.write("review.shown", "agent", cid=ref)
                    self.shell.request_review(summary, ref, seconds=max(8, seconds))
            case p.State(state="Done"):
                self.complete()
            case _:
                pass

    def execute(self, command: p.Command, *, approved: bool = False) -> None:
        run, target = self.run_id, self.target
        assert target is not None
        gate = self.shell.dispatch_gate()
        audit = self.audit

        def job(uia: LiveUia) -> None:
            element = None
            status, detail = "ok", ""
            try:
                if run != self.run_id:
                    raise DispatchRefused("stale", "the task was stopped")
                if command.kind != "press":
                    element = uia.resolve(command.target)
                Executor(gate, target.pid, uia.focus_is_password).run(command, element, approved=approved)
            except Precondition as exc:
                status, detail = "precondition_failed", str(exc)
            except DispatchRefused as exc:
                status, detail = "blocked", f"{exc.code}: {exc}"
            except Exception as exc:
                status, detail = "error", f"{type(exc).__name__}: {exc}"
            audit.command(command, element, status, detail)
            self.executed.emit(run, command.cid, status, detail)

        self.worker.submit(job)

    def on_executed(self, run: int, cid: str, status: str, detail: str) -> None:
        if run != self.run_id or not self.running:
            return
        self.pending.pop(cid, None)
        self.link.send(p.ActionResult(ref=cid, status=status, error=detail or None))  # type: ignore[arg-type]
        if status in ("blocked", "error"):
            self.interrupt("stop_button", f"I stopped: {detail}")
            return
        QTimer.singleShot(AFTER_ACTION_MS, self.take_snapshot)

    # ---- review -------------------------------------------------------------------------------------

    def on_confirmed(self, cid: str) -> None:
        command = self.pending.get(cid)
        if command is None or not self.running:
            return
        self.audit.write("review.approved", "user", cid=cid)
        self.link.send(p.ConfirmReply(ref=cid, decision="approve"))
        run = self.run_id

        def go() -> None:
            if run != self.run_id or not self.running or self.target is None:
                return
            front = allowlist.foreground_window()
            if front is None or front.pid != self.target.pid:
                allowlist.bring_to_front(self.target.hwnd)
            try:
                self.guard.arm()
            except GuardError as exc:
                self.interrupt("stop_button", str(exc))
                return
            self.execute(command, approved=True)

        QTimer.singleShot(SETTLE_MS, go)

    def on_cancelled(self, cid: str, reason: str) -> None:
        self.audit.write("review.cancelled", "user" if reason == "user" else "agent", cid=cid, reason=reason)
        if cid not in self.pending or not self.running:
            return
        self.pending.pop(cid, None)
        self.link.send(p.ConfirmReply(ref=cid, decision="timeout" if reason == "timeout" else "cancel"))
        why = "No answer, so I did not do it." if reason == "timeout" else "Cancelled. I did not do that."
        self.interrupt("stop_button", why)

    # ---- ending -------------------------------------------------------------------------------------

    def complete(self) -> None:
        self.run_id += 1
        self.running = False
        self.pending = {}
        self.guard.disarm()
        self.shell.end_session()
        self.audit.write("task.done", "agent")
        self.finish_exit(failed=False)

    def interrupt(self, kind: str, text: str, *, failed: bool = True) -> None:
        was_running = self.running
        self.run_id += 1
        self.running = False  # before anything that can re-enter through a signal
        self.pending = {}
        winapi.set_pause_event()
        self.guard.disarm()
        self.link.send(p.UserInterrupt(kind=kind, state="paused"))  # type: ignore[arg-type]
        self.shell.pause()
        self.message(text)
        if was_running:
            self.audit.write(
                "interrupt", "user" if kind != "stop_button" else "agent", kind=kind, detail=text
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
        kind = reason if reason in words else "hotkey"
        self.interrupt(kind, f"Paused because {words.get(reason, reason)}. Type continue to carry on.")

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
        if not self.running:
            self.app.quit()

    def finish_exit(self, *, failed: bool) -> None:
        if self.args.exit_when_done:
            QTimer.singleShot(1500, lambda: self.app.exit(1 if failed else 0))

    def shutdown(self) -> None:
        self.running = False
        self.tracker.stop()
        winapi.set_pause_event()
        self.shell.close()
        self.guard.close()
        self.link.close()
        self.worker.close()


def start_engine(token: str) -> tuple[subprocess.Popen[str], int]:
    env = {**os.environ, "UPDRAFT_LAUNCH_TOKEN": token}
    process = subprocess.Popen(
        [sys.executable, "-m", "updraft.server"], env=env, stdout=subprocess.PIPE, text=True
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
        raise RuntimeError("the engine did not start (see the message above; is NVIDIA_API_KEY set?)")
    return process, port


def start_fixture() -> subprocess.Popen[bytes]:
    script = Path(__file__).resolve().parents[1] / "fixture" / "app.py"
    return subprocess.Popen([sys.executable, str(script)])  # noqa: S603 - fixed argv, our own script


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="updraft", description="Updraft computer-use agent.")
    parser.add_argument("--mode", choices=["watch", "drive"], default="watch")
    parser.add_argument("--allow", action="append", default=[], help="an exe name it may act in; repeatable")
    parser.add_argument("--demo", action="store_true", help="open the fixture app as something to try it on")
    parser.add_argument("--task", default="", help="start this task straight away")
    parser.add_argument("--exit-when-done", action="store_true")
    args = parser.parse_args(argv)

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    token = secrets.token_urlsafe(32)
    fixture = start_fixture() if args.demo else None
    engine: subprocess.Popen[str] | None = None
    controller: Controller | None = None
    try:
        engine, port = start_engine(token)
        link = Link(port, token)
        audit = AuditLog(Path.home() / ".updraft" / "audit")
        controller = Controller(app, args, link, audit)
        link.send(p.SessionStart(session_id=uuid.uuid4().hex, mode=args.mode))
        controller.shell.show_bar()
        hint = (
            "Click the box and tell me what to do."
            if controller.drive
            else "Watch-only: I will only suggest."
        )
        controller.message(hint)
        if args.task:
            ctl, deadline = controller, time.monotonic() + 20

            def autostart() -> None:
                ctl.track()
                if ctl.target is not None:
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
        return 1
    finally:
        if controller is not None:
            controller.shutdown()
        if engine is not None:
            engine.terminate()
        if fixture is not None:
            fixture.terminate()


if __name__ == "__main__":
    sys.exit(main())
