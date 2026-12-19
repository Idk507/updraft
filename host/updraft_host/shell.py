"""The overlay shell: builds the panel (the command bar), the orb, the companion cursor and the review pill
THROUGH the overlay guard and ties them to what the agent is doing, so the UI widgets stay pure presentation.

There are two faces. The PANEL is the command bar with its answer; it can be dragged and remembers where it
was left. The ORB is a small round always-on-top window that is on screen whenever the panel is collapsed:
the way back after Minimise, and the place Stop lives while the panel is away. Exactly one of them hosts Stop
at any time, and the shell checks that one (``stop_problems``).

What this module guarantees (docs/safety-invariants.md):

* INV-11: no window is ever shown unless it is capture-excluded (``attach`` fails closed): the panel, the orb,
  the companion cursor and the review pill all go through it. The whole process is audited too
  (``ProcessWindowAudit``), so tooltips and menus are covered.
* INV-3: Stop signals the pause event directly, before anything else, and is never hidden while the agent can
  act. The panel may collapse to the orb, but only after the orb's Stop is shown and verified reachable
  (otherwise the panel stays); the switch is one step, so there is no moment without a Stop. WM_CLOSE is
  ignored on both windows, and if the window that hosts Stop goes away anyway (hidden from outside, shell
  closed) while the agent can act, the session is paused. Both faces are kept on a screen while they are
  dragged and when the monitor layout changes. A surface that cannot be made safe means no session:
  ``start_session`` refuses.
* INV-2: if any overlay window is blocked, the guard hides it and tells the shell in the same call (no
  event-loop turn in between); the shell then signals the pause event ITSELF and calls ``on_blocked``, so
  a host callback that forgets to pause still cannot leave the executor running (the gate also checks the
  shell's state).
* INV-5: a review that cannot be shown safely is CANCELLED, never confirmed. Every ``request_review`` ends
  in exactly one of ``review_confirmed`` or ``review_cancelled``. Confirm after a block, pause or stale id
  is turned into a cancel.
* INV-7: the user can type in the bar (and press keys in the pill) only while the agent cannot act. Focus is
  revoked synchronously whenever the agent is allowed to act again, and ``overlay_can_take_focus`` feeds
  the input executor's ``DispatchGate`` so agent input is refused while any overlay holds focus. The orb
  never takes focus at all.
  The companion cursor is a passive, click-through window: it takes no click and no key, it is not counted
  in ``overlay_can_take_focus``, and the OS hit test skips it, so it never blocks the app below and the gate
  never sees it as a target. It is re-verified with the others (``reverify``).

Everything here runs on the Qt thread. ``overlay_can_take_focus`` only reads booleans, so the executor
thread may call it.
"""

from __future__ import annotations

import contextlib
import enum
import time
from collections.abc import Callable

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QRect, QSize, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from updraft_host.input.gate import DispatchGate
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win
from updraft_host.ui import placement
from updraft_host.ui.command_bar import BarState, BarStrings, CommandBar
from updraft_host.ui.cursor import CompanionCursor, CursorState
from updraft_host.ui.orb import SIZE as ORB_SIZE
from updraft_host.ui.orb import Orb
from updraft_host.ui.placement import Area
from updraft_host.ui.review_pill import PillStrings, ReviewPill
from updraft_host.ui.state import OrbPlace, PanelPlace, UiState

TOP_MARGIN = 16
GAP = 8
ORB_MARGIN = 4  # between the orb's window and the screen edge it snaps to
PILL_TICK_MS = 1000
BAR_WATCH_MS = 500  # how often the real visibility of the Stop button is checked while the agent can act


class Activity(enum.Enum):
    IDLE = "idle"  # nothing running; the user may type
    RUNNING = "running"  # the agent may act; nobody may take focus
    AWAITING_REVIEW = "awaiting_review"  # a review pill is up; the user may use its keyboard
    PAUSED = "paused"  # stopped or blocked; the user may type


_NEEDS_STOP = frozenset({BarState.LISTENING, BarState.THINKING, BarState.ACTING, BarState.AWAITING_REVIEW})

# What the companion cursor shows for what the bar shows. IDLE (and OFFLINE) hide it.
_CURSOR_STATE = {
    BarState.IDLE: CursorState.IDLE,
    BarState.OFFLINE: CursorState.IDLE,
    BarState.LISTENING: CursorState.WORKING,
    BarState.THINKING: CursorState.WORKING,
    BarState.ACTING: CursorState.WORKING,
    BarState.AWAITING_REVIEW: CursorState.PAUSED,
    BarState.PAUSED: CursorState.PAUSED,
    BarState.DONE: CursorState.DONE,
    BarState.ERROR: CursorState.ERROR,
}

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
        ui_state: UiState | None = None,
        areas: Callable[[], list[Area]] = placement.screen_areas,
    ) -> None:
        """``on_blocked(reason)`` must pause the session without blocking (set an event, no I/O). Raises
        ``OverlayError`` if the panel or the orb cannot be made capture-safe: do not start a session then.
        ``ui_state`` is where the orb and the panel were left (default: the user's file); ``areas`` lists the
        usable screen areas (default: the real screens)."""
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
        self.collapse_refused = ""  # why the last collapse did not happen (for the host's message)
        self._collapsed = False  # True: the orb hosts Stop; False: the panel does
        self._switching = False  # between the two: one of them is always up, but a Hide event is expected
        self._areas = areas
        self.ui_state = ui_state if ui_state is not None else UiState.load()
        self._panel_pos: QPoint | None = (
            QPoint(self.ui_state.panel.x, self.ui_state.panel.y) if self.ui_state.panel else None
        )

        self.audit = win.ProcessWindowAudit(app, self._handle_blocked)
        self.bar = CommandBar(bar_strings)
        self.orb = Orb(bar_strings)
        self.cursor = CompanionCursor()
        try:
            self.bar_guard = win.attach(
                self.bar,
                win.WindowClass.INTERACTIVE,
                on_blocked=self._handle_blocked,
                can_take_focus=self._bar_may_take_focus,
            )
            # The orb never takes the keyboard: its focus rule always says no (INV-7).
            self.orb_guard = win.attach(
                self.orb,
                win.WindowClass.INTERACTIVE,
                on_blocked=self._handle_blocked,
                can_take_focus=lambda: False,
            )
            # The companion cursor is a PASSIVE window: click-through, never active, so it cannot take a click
            # or the keyboard. It is not counted in ``overlay_can_take_focus``. It never shows itself without
            # this guard (INV-11); a failure here, like the orb's, means no session.
            self.cursor_guard = win.attach(
                self.cursor,
                win.WindowClass.PASSIVE,
                on_blocked=self._handle_blocked,
                can_take_focus=lambda: False,
            )
            self.cursor.bind(self.cursor_guard)
        except winapi.OverlayError:
            app.removeEventFilter(self.audit)
            raise
        self.bar.stop_requested.connect(self._on_stop)
        self.orb.stop_requested.connect(self._on_stop)
        self.bar.minimize_requested.connect(self._on_minimize)
        self.bar.typing_requested.connect(self._on_typing_requested)
        self.bar.submitted.connect(self.command_submitted)
        self.bar.state_changed.connect(lambda _state: self._sync_orb())
        self.orb.clicked.connect(self._on_orb_clicked)
        self.bar.moved.connect(self._reposition_pill)
        self.orb.moved.connect(self._reposition_pill)
        self.bar.drag_finished.connect(self._on_bar_released)
        self.orb.drag_finished.connect(self._on_orb_released)
        self.bar.drag.constrain = self._constrain  # never dragged where Stop could not be reached
        self.orb.disc.drag.constrain = self._constrain
        self.bar.installEventFilter(self)
        self.orb.installEventFilter(self)
        app.aboutToQuit.connect(self.close)  # the event loop ending takes Stop away: pause first
        app.screenAdded.connect(self._screen_added)
        app.screenRemoved.connect(self._screens_changed)
        app.primaryScreenChanged.connect(self._screens_changed)
        for screen in QGuiApplication.screens():
            self._watch_screen(screen)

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
        return (
            self.bar_guard.activation_allowed
            or self.orb_guard.activation_allowed
            or (pill_guard is not None and pill_guard.activation_allowed)
        )

    def agent_may_act(self) -> bool:
        """True only while running with nothing blocked and no review pending. Feeds the executor's gate."""
        return not self._blocked and self._activity is Activity.RUNNING

    def dispatch_gate(self) -> DispatchGate:
        return DispatchGate(self.overlay_can_take_focus, self.agent_may_act)

    def _set_state(self, new: Activity) -> None:
        self._activity = new
        self.bar.set_state(_BAR_STATE[new])
        self._sync_orb()
        self._revoke_focus_not_permitted()

    def _acting(self) -> bool:
        """The agent can act, or a review for it is open: Stop must be reachable."""
        return self._activity in (Activity.RUNNING, Activity.AWAITING_REVIEW)

    def _orb_wants_stop(self) -> bool:
        """The orb carries Stop whenever something is going on that Stop would end."""
        return self._acting() or self.bar.state in _NEEDS_STOP

    def _sync_orb(self) -> None:
        """Make the orb show what the bar shows, and give it Stop while there is something to stop."""
        try:
            self.orb.set_state(self.bar.state)
            self.orb.set_can_act(self._orb_wants_stop())
        except RuntimeError:
            pass  # the windows are being torn down
        self._sync_cursor()

    def _sync_cursor(self) -> None:
        """The companion cursor shows what the bar shows. While blocked or closing it stays away."""
        try:
            allowed = not self._blocked and not self._closing
            if self.cursor.enabled != allowed:
                self.cursor.enabled = allowed
            if allowed:
                self.cursor.set_state(_CURSOR_STATE[self.bar.state])
        except RuntimeError:
            pass  # the windows are being torn down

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

    def reverify(self) -> list[str]:
        """Re-read every overlay window (panel, orb, companion cursor): capture exclusion and window styles.
        A window that drifted is repaired once; one that cannot be repaired is hidden and reported."""
        return [*self.bar_guard.reverify(), *self.orb_guard.reverify(), *self.cursor_guard.reverify()]

    def recover(self) -> None:
        """After a block: only when the bar re-verifies and no un-excluded window is up does the shell trust
        itself again. Leaves the session paused; ``start_session`` resumes it."""
        problems = self.reverify()
        if problems:
            raise ShellError("the command bar is still not safe: " + "; ".join(problems))
        stray = win.find_unexcluded_windows()
        if stray:
            raise ShellError("windows that are not capture-excluded are visible: " + ", ".join(stray))
        self._set_state(Activity.PAUSED)
        self._show_bar()  # only once the bar is really back does the shell trust itself again
        self._blocked = False
        self._sync_cursor()

    # ---- the bar ------------------------------------------------------------------------------------

    def bar_visible(self) -> bool:
        return winapi.is_window_visible(win.hwnd_of(self.bar))

    def orb_visible(self) -> bool:
        return winapi.is_window_visible(win.hwnd_of(self.orb))

    @property
    def is_collapsed(self) -> bool:
        """True while the orb, not the panel, is what the user sees (and where Stop is)."""
        return self._collapsed

    def stop_problems(self) -> list[str]:
        """Why the Stop button could not be clicked right now (empty list = it can). Reads real Win32 state:
        visible, not minimised, enabled, on a monitor, not clipped away, not faint, and the OS says the window
        itself, not another window, is at the Stop button's centre (INV-3). Checks the face that hosts Stop:
        the panel, or the orb while the panel is collapsed."""
        if self._collapsed:
            return self._problems_of(self.orb, self.orb.stop)
        return self._problems_of(self.bar, self.bar.stop)

    def _problems_of(self, window: QWidget, stop: QWidget) -> list[str]:
        problems = self._stop_problems_raw(window, stop)
        # The companion cursor is a small click-through window that flies over the screen, so for a moment it
        # can be above Stop. It takes no click (WS_EX_TRANSPARENT, checked by its guard), so Stop stays
        # clickable; do not let the 500 ms watch pause the session over it. Nothing else is excused.
        try:
            own = winapi.covers_message(win.hwnd_of(self.cursor))
        except winapi.OverlayError:
            return problems
        if own in problems and not self.cursor.is_gliding:
            self.cursor.hide_now()  # it has arrived and sits over Stop: put it away, do not excuse it
            return self._stop_problems_raw(window, stop)
        return [p for p in problems if p != own]

    @staticmethod
    def _stop_problems_raw(window: QWidget, stop: QWidget) -> list[str]:
        try:
            hwnd = win.hwnd_of(window)
            if not stop.isVisibleTo(window) or not stop.isEnabled():
                return ["the Stop button widget is hidden or disabled"]
            left, top, _right, _bottom = winapi.window_rect(hwnd)
            box = stop.geometry()  # the window's own layout: relative to it, and the window is frameless
            scale = window.devicePixelRatioF()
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
        """Open the panel and put the orb away. It opens where the user left it, else next to the orb."""
        if self._blocked:
            raise ShellError("an overlay window was blocked; call recover() first")
        self._show_bar()

    expand = show_bar

    def _show_bar(self) -> None:
        self._switching = True
        try:
            self._place(self.bar, top=TOP_MARGIN)
            if self.bar.isVisible() and not self.bar_visible():
                self.bar.hide()  # Qt and Windows disagree (hidden from outside): make Qt let go first
            self.bar_guard.show()
            self.bar.repaint()
            if not self.bar_visible():
                raise ShellError("the command bar could not be shown safely")
            self._collapsed = False  # the panel is up and verified: only now may the orb go
            self.orb.hide()
        finally:
            self._switching = False
        self._reposition_pill()

    def show_orb(self) -> bool:
        """Show the orb with the panel collapsed (for example at start-up). False if that cannot be done."""
        return self.collapse()

    def collapse(self) -> bool:
        """Fold the panel away to the orb. The orb is shown, and its Stop checked, BEFORE the panel goes: if
        it cannot be made safe the panel stays and this returns False (INV-3). Safe to call at any time."""
        if self._blocked:
            return False
        if self._collapsed and self.orb.isVisible() and not self.bar.isVisible():
            return True
        self._switching = True
        try:
            try:
                self._show_orb()
                if self._orb_wants_stop():
                    problems = self._orb_problems_once_it_is_up()
                    if problems:
                        raise ShellError(
                            "the Stop button on the orb is not reachable: " + "; ".join(problems)
                        )
            except ShellError as exc:
                self.collapse_refused = str(exc)
                self.orb.hide()
                return False
            self._collapsed = True
            self.bar.hide()
        finally:
            self._switching = False
        self._reposition_pill()
        return True

    def _orb_problems_once_it_is_up(self) -> list[str]:
        """A translucent window is not hit-testable until Windows has its first frame, a few ms after it is
        shown, so the first look can say "another window is at the Stop button". Look again for up to ~150 ms
        (the panel is still up meanwhile, so Stop is never without a home). Still wrong then: it is real."""
        problems = self._problems_of(self.orb, self.orb.stop)
        for _ in range(15):
            if not problems:
                break
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents, 10)
            time.sleep(0.01)
            problems = self._problems_of(self.orb, self.orb.stop)
        return problems

    def _show_orb(self) -> None:
        self._sync_orb()
        self._place(self.orb, top=TOP_MARGIN)
        if self.orb.isVisible() and not self.orb_visible():
            self.orb.hide()
        self.orb_guard.show()
        self.orb.raise_()  # above the panel it may be sitting on: Stop on the orb must be the one that is hit
        self.orb.repaint()
        if not self.orb_visible():
            raise ShellError("the orb could not be shown safely")

    def hide_bar(self) -> bool:
        """Collapse the panel to the orb, only when idle (``collapse`` also works while the agent acts, after
        checking the orb's Stop). Returns whether it is now collapsed."""
        if self._activity is not Activity.IDLE:
            return False
        return self.collapse()

    def _on_typing_requested(self) -> None:
        """The user clicked the text box. Let it take keyboard focus, but only when the agent cannot act."""
        with contextlib.suppress(ShellError):
            self.focus_bar()
            # The click that asked for this was delivered before the window could be activated: do it again
            # once the event has finished, as the user would expect.
            QTimer.singleShot(80, self._take_typing_focus)

    def _take_typing_focus(self) -> None:
        if self._bar_may_take_focus() and self.bar_guard.activation_allowed:
            self.bar.activateWindow()
            self.bar.input.setFocus()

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
        host_guard = self.orb_guard if self._collapsed else self.bar_guard
        problems = [*host_guard.reverify(), *self.cursor_guard.reverify()]
        if problems or self._blocked:
            raise ShellError(
                "the command bar is not safe: " + "; ".join(problems or self.blocked_reasons[-1:])
            )
        if self._collapsed:
            self.orb.set_can_act(True)  # Stop goes up first; only then is there something to verify
        # After the bar was hidden and shown again, or gave up focus, its translucent surface can be empty:
        # nothing on screen, and clicks fall through to the app below. Paint it, then check what is there.
        (self.orb if self._collapsed else self.bar).repaint()
        unreachable = self._orb_problems_once_it_is_up() if self._collapsed else self.stop_problems()
        if unreachable:
            self._sync_orb()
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
        if (
            self._blocked
            or self._switching
            or self._activity not in (Activity.RUNNING, Activity.AWAITING_REVIEW)
        ):
            return  # while the orb and the panel trade places, neither may be up for a moment
        unreachable = self.stop_problems()
        if unreachable:
            self._handle_blocked(
                "the Stop button is not reachable while the agent may act: " + "; ".join(unreachable)
            )

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        bar = self.__dict__.get("bar")  # absent during Python teardown; Qt may still call us
        orb = self.__dict__.get("orb")
        if bar is None or orb is None or (obj is not bar and obj is not orb):
            return False
        kind = event.type()
        if kind == QEvent.Type.Close and not self._closing:
            event.ignore()  # WM_CLOSE from anything cannot remove the Stop button
            return True
        if kind == QEvent.Type.Hide and not self._closing and not self._switching and self._acting():
            hosts_stop = obj is orb if self._collapsed else obj is bar
            guard = self.orb_guard if obj is orb else self.bar_guard
            if hosts_stop and not guard.blocking:
                what = "the orb" if obj is orb else "command bar"
                self._handle_blocked(f"{what} was hidden while the agent may act")
        elif kind == QEvent.Type.Resize and obj is bar and bar.isVisible():
            self._clamp_bar()  # an answer made the panel taller: keep all of it on screen
            self._reposition_pill()
        return False

    def _on_minimize(self) -> None:
        self.collapse()

    def _on_orb_clicked(self) -> None:
        try:
            if self._blocked:
                self.recover()
            else:
                self._show_bar()
        except ShellError:
            pass  # still not safe: the orb stays, and so does its explanation (the session is paused)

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
        self._place(pill, top=self._host_rect().bottom() + GAP)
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

    def _host_rect(self) -> QRect:
        """The window the user is looking at: the panel, or the orb (with Stop) when collapsed."""
        return (self.orb if self._collapsed and self.orb.isVisible() else self.bar).geometry()

    def _area_at(self, rect: QRect, name: str = "") -> Area:
        return placement.pick_area(self._areas(), point=rect.center(), name=name)

    def _constrain(self, rect: QRect) -> QRect:
        """Where a dragged window may go: wholly on the screen it is over."""
        return placement.clamp(rect, self._area_at(rect).rect)

    def _place(self, widget: QWidget, *, top: int) -> None:
        """Put a window where it belongs and size it. ``top`` is only a hint for cards; the panel and the orb
        are placed from what the user left (or beside each other), never re-centred."""
        _ = top
        widget.adjustSize()
        if widget is self.bar:
            self._place_panel()
        elif widget is self.orb:
            self._place_orb()
        else:
            self._place_card(widget)

    def _orb_place(self) -> OrbPlace:
        return self.ui_state.orb or OrbPlace()

    def _orb_disc_rect(self) -> QRect:
        place = self._orb_place()
        area = placement.pick_area(self._areas(), name=place.screen)
        size = QSize(ORB_SIZE, ORB_SIZE)
        return placement.edge_rect(place.edge, place.along, size, area.rect, ORB_MARGIN)

    def _place_orb(self) -> None:
        disc = self._orb_disc_rect()
        area = placement.pick_area(self._areas(), name=self._orb_place().screen)
        # Stop opens towards the middle of the screen, so it always has room.
        self.orb.set_stop_side("right" if disc.center().x() < area.rect.center().x() else "left")
        self.orb.adjustSize()
        window = QRect(disc.topLeft() - self.orb.disc_offset(), self.orb.size())
        self.orb.move(placement.clamp(window, area.rect).topLeft())

    def _place_panel(self) -> None:
        size = self.bar.size()
        areas = self._areas()
        if self._panel_pos is not None:  # where the user left it
            saved = self.ui_state.panel
            rect = QRect(self._panel_pos, size)
            area = placement.pick_area(areas, point=rect.center(), name=saved.screen if saved else "")
        else:  # next to the orb
            disc = self._orb_disc_rect()
            area = placement.pick_area(areas, name=self._orb_place().screen)
            # Keep clear of the room the orb's Stop pill takes when it opens towards the middle.
            room = self.orb.stop.sizeHint().width()
            toward_middle = disc.center().x() > area.rect.center().x()
            anchor = disc.adjusted(-room if toward_middle else 0, 0, 0 if toward_middle else room, 0)
            rect = placement.beside(anchor, size, area.rect, GAP)
        self.bar.move(placement.clamp(rect, area.rect).topLeft())

    def _clamp_bar(self) -> None:
        rect = self.bar.geometry()
        moved = placement.clamp(rect, self._area_at(rect).rect)
        if moved.topLeft() != rect.topLeft():
            self.bar.move(moved.topLeft())

    def _place_card(self, widget: QWidget) -> None:
        """The review card: beside the panel or orb, never on top of it, always on a screen."""
        host = self._host_rect()
        area = self._area_at(host)
        widget.move(placement.next_to(host, widget.size(), area.rect, GAP).topLeft())

    def _reposition_pill(self) -> None:
        pill = self._pill
        if pill is not None and pill.isVisible():
            self._place(pill, top=0)

    def _on_bar_released(self) -> None:
        """The panel was dropped: keep it where the user put it, here and after a restart."""
        rect = self.bar.geometry()
        area = self._area_at(rect)
        self._panel_pos = rect.topLeft()
        self.ui_state.panel = PanelPlace(rect.x(), rect.y(), area.name)
        self.ui_state.save()
        self._reposition_pill()

    def _on_orb_released(self) -> None:
        """The orb was dropped: it snaps to the nearest screen edge, and the panel will open next to it."""
        disc = QRect(self.orb.pos() + self.orb.disc_offset(), QSize(ORB_SIZE, ORB_SIZE))
        area = self._area_at(disc)
        edge, fraction, _rect = placement.snap(disc, area.rect, ORB_MARGIN)
        self.ui_state.orb = OrbPlace(edge, fraction, area.name)
        self.ui_state.panel = None
        self._panel_pos = None
        self.ui_state.save()
        self._place_orb()
        self._reposition_pill()

    def _watch_screen(self, screen: object) -> None:
        screen.availableGeometryChanged.connect(self._screens_changed)  # type: ignore[attr-defined]
        screen.geometryChanged.connect(self._screens_changed)  # type: ignore[attr-defined]

    def _screen_added(self, screen: object) -> None:
        self._watch_screen(screen)
        self._screens_changed()

    def _screens_changed(self, *_args: object) -> None:
        QTimer.singleShot(0, self._reclamp)

    def _reclamp(self) -> None:
        """The monitors changed (one was unplugged, the resolution or the taskbar moved): bring what is on
        screen back onto a screen, so neither the orb nor the panel (nor Stop) can end up out of reach."""
        if self._closing:
            return
        if self.orb.isVisible():
            self._place_orb()
        if self.bar.isVisible():
            self._clamp_bar()
        self._reposition_pill()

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
        self.cursor.enabled = False  # hides it and keeps it hidden
        self.bar.hide()
        self.orb.hide()
