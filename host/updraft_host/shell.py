"""The overlay shell: builds the command bar and the review pill THROUGH the overlay guard and ties them to
what the agent is doing, so the UI widgets stay pure presentation.

What this module guarantees (docs/safety-invariants.md):

* INV-11: neither window is ever shown unless it is capture-excluded (``attach`` fails closed). The whole
  process is audited too (``ProcessWindowAudit``), so tooltips and menus are covered.
* INV-3: the bar's Stop signals the pause event directly, before anything else, and is never hidden while
  the agent can act: minimise and WM_CLOSE are ignored, and if the bar goes away anyway (hidden from
  outside, shell closed) while the agent can act, the session is paused. A bar that cannot be made safe
  means no session: ``start_session`` refuses.
* INV-2: if any overlay window is blocked, the guard hides it and tells the shell in the same call (no
  event-loop turn in between); the shell then signals the pause event ITSELF and calls ``on_blocked``, so
  a host callback that forgets to pause still cannot leave the executor running (the gate also checks the
  shell's state).
* INV-5: a review that cannot be shown safely is CANCELLED, never confirmed. Every ``request_review`` ends
  in exactly one of ``review_confirmed`` or ``review_cancelled``. Confirm after a block, pause or stale id
  is turned into a cancel.
* INV-7: the user can type in the bar (and press keys in the pill) only while the agent cannot act. Focus is
  revoked synchronously whenever the agent is allowed to act again, and ``overlay_can_take_focus`` feeds
  the input executor's ``DispatchGate`` so agent input is refused while any overlay holds focus.

Everything here runs on the Qt thread. ``overlay_can_take_focus`` only reads booleans, so the executor
thread may call it.
"""

from __future__ import annotations

import contextlib
import enum
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QScreen
from PySide6.QtWidgets import QApplication, QWidget

from updraft_host.input.gate import DispatchGate
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win
from updraft_host.ui.command_bar import BarState, BarStrings, CommandBar
from updraft_host.ui.review_pill import PillStrings, ReviewPill

TOP_MARGIN = 16
GAP = 8
PILL_TICK_MS = 1000
BAR_WATCH_MS = 500  # how often the real visibility of the Stop button is checked while the agent can act


class Activity(enum.Enum):
    IDLE = "idle"  # nothing running; the user may type
    RUNNING = "running"  # the agent may act; nobody may take focus
    AWAITING_REVIEW = "awaiting_review"  # a review pill is up; the user may use its keyboard
    PAUSED = "paused"  # stopped or blocked; the user may type


_BAR_STATE = {
    Activity.IDLE: BarState.IDLE,
    Activity.RUNNING: BarState.ACTING,
    Activity.AWAITING_REVIEW: BarState.AWAITING_REVIEW,
    Activity.PAUSED: BarState.PAUSED,
}


class ShellError(RuntimeError):
    """The shell refused: the caller must not start, or continue, the agent."""


class OverlayShell(QObject):
    command_submitted = Signal(str)
    stop_requested = Signal()
    review_confirmed = Signal(str)  # action_id
    review_cancelled = Signal(str, str)  # action_id, reason
    blocked = Signal(str)

    def __init__(
        self,
        app: QApplication,
        *,
        on_blocked: Callable[[str], None],
        bar_strings: BarStrings | None = None,
        pill_strings: PillStrings | None = None,
        set_pause: Callable[[], bool] = winapi.set_pause_event,
    ) -> None:
        """``on_blocked(reason)`` must pause the session without blocking (set an event, no I/O). Raises
        ``OverlayError`` if the command bar cannot be made capture-safe: do not start a session then."""
        super().__init__()
        winapi.require_capture_exclusion_support()
        self._app = app
        self._on_blocked = on_blocked
        self._set_pause = set_pause
        self._pill_strings = pill_strings
        self._activity = Activity.IDLE
        self._blocked = False
        self.blocked_reasons: list[str] = []
        self.stop_signalled: bool | None = None  # result of the last Stop click's pause signal
        self._pill: ReviewPill | None = None
        self._pill_guard: win.OverlayGuard | None = None
        self._pending_id = ""
        self._before_review = Activity.RUNNING
        self._closing = False

        self.audit = win.ProcessWindowAudit(app, self._handle_blocked)
        self.bar = CommandBar(bar_strings)
        try:
            self.bar_guard = win.attach(
                self.bar,
                win.WindowClass.INTERACTIVE,
                on_blocked=self._handle_blocked,
                can_take_focus=self._bar_may_take_focus,
            )
        except winapi.OverlayError:
            app.removeEventFilter(self.audit)
            raise
        self.bar.stop_requested.connect(self._on_stop)
        self.bar.minimize_requested.connect(self._on_minimize)
        self.bar.submitted.connect(self.command_submitted)
        self.bar.installEventFilter(self)
        app.aboutToQuit.connect(self.close)  # the event loop ending takes Stop away: pause first

        self._timer = QTimer(self)
        self._timer.setInterval(PILL_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._bar_watch = QTimer(self)
        self._bar_watch.setInterval(BAR_WATCH_MS)
        self._bar_watch.timeout.connect(self._check_bar_visible)
        self._bar_watch.start()

    # ---- state --------------------------------------------------------------------------------------

    @property
    def activity(self) -> Activity:
        return self._activity

    @property
    def is_blocked(self) -> bool:
        return self._blocked

    def _bar_may_take_focus(self) -> bool:
        return not self._blocked and self._activity in (Activity.IDLE, Activity.PAUSED)

    def _pill_may_take_focus(self) -> bool:
        return not self._blocked and self._activity is Activity.AWAITING_REVIEW

    def overlay_can_take_focus(self) -> bool:
        """True while any overlay is open for the user to type in. Feeds the executor's DispatchGate."""
        pill_guard = self._pill_guard
        return self.bar_guard.activation_allowed or (pill_guard is not None and pill_guard.activation_allowed)

    def agent_may_act(self) -> bool:
        """True only while running with nothing blocked and no review pending. Feeds the executor's gate."""
        return not self._blocked and self._activity is Activity.RUNNING

    def dispatch_gate(self) -> DispatchGate:
        return DispatchGate(self.overlay_can_take_focus, self.agent_may_act)

    def _set_state(self, new: Activity) -> None:
        self._activity = new
        self.bar.set_state(_BAR_STATE[new])
        self._revoke_focus_not_permitted()

    def _revoke_focus_not_permitted(self) -> None:
        if self.bar_guard.activation_allowed and not self._bar_may_take_focus():
            self._revoke(self.bar_guard)
        pill_guard = self._pill_guard
        if pill_guard is not None and pill_guard.activation_allowed and not self._pill_may_take_focus():
            self._revoke(pill_guard)

    @staticmethod
    def _revoke(guard: win.OverlayGuard) -> None:
        try:
            guard.allow_activation(False)
        except winapi.OverlayError:
            pass  # allow_activation already blocked the window and told the host

    # ---- blocked ------------------------------------------------------------------------------------

    def _signal_pause(self) -> bool:
        """Signal the guard's pause event. Never raises: it runs on failure paths."""
        try:
            return bool(self._set_pause())
        except Exception:
            return False

    def _handle_blocked(self, reason: str) -> None:
        """Called by a guard or the process audit, after it hid the window. Pause first, then clean up."""
        self._blocked = True
        self.blocked_reasons.append(reason)
        self._activity = Activity.PAUSED  # plain assignment: nothing in here may raise before the host hears
        self._signal_pause()  # do not rely on the host callback to do it
        try:
            self._on_blocked(reason)
        finally:
            try:
                self.bar.set_state(BarState.PAUSED)
                self._dismiss_review("blocked")
            finally:
                self.blocked.emit(reason)

    def recover(self) -> None:
        """After a block: only when the bar re-verifies and no un-excluded window is up does the shell trust
        itself again. Leaves the session paused; ``start_session`` resumes it."""
        problems = self.bar_guard.reverify()
        if problems:
            raise ShellError("the command bar is still not safe: " + "; ".join(problems))
        stray = win.find_unexcluded_windows()
        if stray:
            raise ShellError("windows that are not capture-excluded are visible: " + ", ".join(stray))
        self._set_state(Activity.PAUSED)
        self._show_bar()  # only once the bar is really back does the shell trust itself again
        self._blocked = False

    # ---- the bar ------------------------------------------------------------------------------------

    def bar_visible(self) -> bool:
        return winapi.is_window_visible(win.hwnd_of(self.bar))

    def stop_problems(self) -> list[str]:
        """Why the Stop button could not be clicked right now (empty list = it can). Reads real Win32 state:
        visible, not minimised, enabled, on a monitor, not clipped away, not faint, and the OS says the bar
        itself, not another window, is at the Stop button's centre (INV-3)."""
        try:
            hwnd = win.hwnd_of(self.bar)
            if not self.bar.stop.isVisibleTo(self.bar) or not self.bar.stop.isEnabled():
                return ["the Stop button widget is hidden or disabled"]
            left, top, _right, _bottom = winapi.window_rect(hwnd)
            box = self.bar.stop.geometry()  # the bar's own layout: relative to the bar, which is frameless
            scale = self.bar.devicePixelRatioF()
            stop_rect = (
                left + round(box.left() * scale),
                top + round(box.top() * scale),
                left + round((box.right() + 1) * scale),
                top + round((box.bottom() + 1) * scale),
            )
            return winapi.window_reachable(hwnd, stop_rect)
        except winapi.OverlayError as exc:
            return [str(exc)]

    def show_bar(self) -> None:
        if self._blocked:
            raise ShellError("an overlay window was blocked; call recover() first")
        self._show_bar()

    def _show_bar(self) -> None:
        self._place(self.bar, top=TOP_MARGIN)
        if self.bar.isVisible() and not self.bar_visible():
            self.bar.hide()  # Qt and Windows disagree (something hid it from outside): make Qt let go first
        self.bar_guard.show()
        self.bar.repaint()
        if not self.bar_visible():
            raise ShellError("the command bar could not be shown safely")

    def hide_bar(self) -> bool:
        """Hide the bar. Only when idle: Stop must stay on screen while the agent can act (INV-3)."""
        if self._activity is not Activity.IDLE:
            return False
        self.bar.hide()
        return True

    def focus_bar(self) -> None:
        """Let the user type in the bar. Refused while the agent may act (INV-7)."""
        if not self._bar_may_take_focus():
            raise ShellError("the bar cannot take focus while the agent may act")
        try:
            self.bar_guard.allow_activation(True)
        except winapi.OverlayError as exc:
            raise ShellError(str(exc)) from exc
        self.bar.raise_()
        self.bar.activateWindow()
        self.bar.input.setFocus()

    def release_bar_focus(self) -> None:
        self._revoke(self.bar_guard)

    def start_session(self) -> None:
        """Let the agent act (or act again after a pause). Refuses unless the bar, with its Stop button,
        is verified capture-excluded, visible and unable to take focus."""
        if self._blocked:
            raise ShellError("an overlay window was blocked; call recover() first")
        if self._activity is Activity.AWAITING_REVIEW:
            raise ShellError("a review is pending")
        problems = self.bar_guard.reverify()
        if problems or self._blocked:
            raise ShellError(
                "the command bar is not safe: " + "; ".join(problems or self.blocked_reasons[-1:])
            )
        # After the bar was hidden and shown again, or gave up focus, its translucent surface can be empty:
        # nothing on screen, and clicks fall through to the app below. Paint it, then check what is there.
        self.bar.repaint()
        unreachable = self.stop_problems()
        if unreachable:
            raise ShellError("the Stop button is not reachable: " + "; ".join(unreachable))
        self._revoke(self.bar_guard)
        if self.bar_guard.activation_allowed:
            raise ShellError("the command bar could not give up keyboard focus")
        self._set_state(Activity.RUNNING)

    def pause(self, reason: str = "paused") -> None:
        """The host or guard paused the session. A pending review is cancelled; it is asked again later."""
        self._set_state(Activity.PAUSED)
        self._dismiss_review(reason if reason in ("blocked", "paused") else "paused")

    def end_session(self) -> None:
        """The session is over. If the agent could still act, pause first so the executor is stopped before
        the bar becomes hideable again (INV-3)."""
        if self._activity in (Activity.RUNNING, Activity.AWAITING_REVIEW):
            self._signal_pause()
            self._activity = Activity.PAUSED  # before the review is dismissed: no moment reports "running"
        self._dismiss_review("paused")
        self._set_state(Activity.IDLE)

    def _on_stop(self) -> None:
        # Signal the guard's event FIRST: the quickest, most reliable stop is one that waits for nothing.
        # Whatever happens to it, the shell still pauses and the host is still told to stop.
        self.stop_signalled = self._signal_pause()
        try:
            self._set_state(Activity.PAUSED)
            self._dismiss_review("paused")
        finally:
            self.stop_requested.emit()

    def _check_bar_visible(self) -> None:
        """While the agent can act, the Stop button must really be on screen (read from Win32, not Qt)."""
        if self._blocked or self._activity not in (Activity.RUNNING, Activity.AWAITING_REVIEW):
            return
        unreachable = self.stop_problems()
        if unreachable:
            self._handle_blocked(
                "the Stop button is not reachable while the agent may act: " + "; ".join(unreachable)
            )

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        bar = self.__dict__.get("bar")  # absent during Python teardown; Qt may still call us
        if bar is None or obj is not bar:
            return False
        kind = event.type()
        if kind == QEvent.Type.Close and not self._closing:
            event.ignore()  # WM_CLOSE from anything cannot remove the Stop button
            return True
        if (
            kind == QEvent.Type.Hide
            and not self._closing
            and not self.bar_guard.blocking
            and self._activity in (Activity.RUNNING, Activity.AWAITING_REVIEW)
        ):
            self._handle_blocked("command bar was hidden while the agent may act")
        return False

    def _on_minimize(self) -> None:
        self.hide_bar()  # ignored unless idle

    # ---- the review pill ----------------------------------------------------------------------------

    def request_review(self, action: str, action_id: str, seconds: int = 5, *, reason: str = "") -> None:
        """Ask the user to confirm ``action``. Always ends in exactly one of ``review_confirmed`` or
        ``review_cancelled``; if the pill cannot be shown safely the result is a cancel (INV-5)."""
        if self._blocked or self._pill is not None or self._activity is not Activity.RUNNING:
            self.review_cancelled.emit(action_id, "unavailable")
            return
        pill = ReviewPill(action, self._pill_strings, reason=reason, action_id=action_id, seconds=seconds)
        try:
            guard = win.attach(
                pill,
                win.WindowClass.INTERACTIVE,
                on_blocked=self._handle_blocked,
                can_take_focus=self._pill_may_take_focus,
            )
        except winapi.OverlayError:
            pill.deleteLater()
            self.review_cancelled.emit(action_id, "unavailable")
            return
        self._pill, self._pill_guard, self._pending_id = pill, guard, action_id
        self._before_review = self._activity
        pill.confirmed.connect(self._on_review_confirmed)
        pill.cancelled.connect(self._on_review_cancelled)
        self._set_state(Activity.AWAITING_REVIEW)
        self._place(pill, top=self.bar.geometry().bottom() + GAP if self.bar.isVisible() else TOP_MARGIN)
        guard.show()
        if self._blocked or not winapi.is_window_visible(win.hwnd_of(pill)):
            self._dismiss_review("unavailable")  # not shown, so it cannot be answered: cancel
            return
        self._timer.start()

    def focus_review(self) -> None:
        """Keyboard access to the pill for the user, only while the review is pending."""
        guard = self._pill_guard
        if guard is None or self._pill is None or not self._pill_may_take_focus():
            raise ShellError("no review is pending")
        try:
            guard.allow_activation(True)
        except winapi.OverlayError as exc:
            raise ShellError(str(exc)) from exc
        self._pill.raise_()
        self._pill.activateWindow()
        self._pill.cancel.setFocus()  # Cancel, never Confirm, takes the first keypress

    def _tick(self) -> None:
        if self._pill is not None:
            self._pill.tick()
        else:
            self._timer.stop()

    def _dismiss_review(self, reason: str) -> None:
        pill = self._pill
        if pill is None:
            return
        action_id = self._pending_id
        try:
            pill.dismiss(reason)  # emits cancelled -> _on_review_cancelled -> cleanup
        except RuntimeError:
            # The widget is already gone, so it cannot emit: finish here, still exactly one outcome (INV-5).
            self._finish_review()
            self.review_cancelled.emit(action_id, reason)

    def _finish_review(self) -> None:
        """Take the pill down. Focus goes first, synchronously, so no keystroke can still be going to it."""
        self._timer.stop()
        pill, guard = self._pill, self._pill_guard
        self._pill, self._pill_guard, self._pending_id = None, None, ""
        if guard is not None and guard.activation_allowed:
            self._revoke(guard)
        if pill is not None:
            try:
                pill.hide()
                pill.deleteLater()
            except RuntimeError:
                pass

    def _on_review_confirmed(self, action_id: str) -> None:
        valid = (
            not self._blocked
            and self._pill is not None
            and action_id == self._pending_id
            and self._activity is Activity.AWAITING_REVIEW
        )
        self._finish_review()
        if not valid:
            self.review_cancelled.emit(action_id, "blocked")  # fail closed: never confirm on a bad state
            return
        self._set_state(Activity.RUNNING)
        self.review_confirmed.emit(action_id)

    def _on_review_cancelled(self, action_id: str, reason: str) -> None:
        if self._pill is None:
            return
        self._finish_review()
        if self._activity is Activity.AWAITING_REVIEW:
            self._set_state(self._before_review)
        self.review_cancelled.emit(action_id, reason)

    # ---- placement and teardown ---------------------------------------------------------------------

    @staticmethod
    def _screen() -> QScreen | None:
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _place(self, widget: QWidget, *, top: int) -> None:
        screen = self._screen()
        widget.adjustSize()
        if screen is None:
            return
        geo = screen.availableGeometry()
        widget.move(geo.center().x() - widget.width() // 2, max(geo.top() + TOP_MARGIN, top))

    def close(self) -> None:
        """Shut the shell down. If the agent could still act, pause it first: closing takes Stop away."""
        if self._activity in (Activity.RUNNING, Activity.AWAITING_REVIEW) and not self._blocked:
            self._signal_pause()
            with contextlib.suppress(Exception):  # the event is already signalled
                self._on_blocked("overlay shell closed while the agent may act")
        self._closing = True
        self._activity = Activity.PAUSED
        self._dismiss_review("paused")
        self._timer.stop()
        self._bar_watch.stop()
        self._app.removeEventFilter(self.audit)
        self.bar.hide()
