"""Make a Qt widget into an overlay window that the agent cannot see (INV-11).

Two window classes (see docs/ui/design-spec.md):

* PASSIVE: highlights, circles, the companion cursor. Click-through and never active.
* INTERACTIVE: the command bar and the review pill. Takes clicks (Stop and Confirm must work) but is
  never activated by being shown or clicked, so it cannot steal focus from the app being driven.

Both are excluded from capture. The order matters, because Qt rewrites window styles whenever it
re-creates the native window:

    Qt flags and attributes  ->  create the native window (winId)  ->  Win32 styles, topmost, frame refresh
    ->  capture exclusion  ->  read everything back  ->  only then show.

``attach`` does all of that and raises ``OverlayError`` if anything did not stick, so a widget that failed
is never shown. ``OverlayGuard`` then keeps watching (native window re-created, any Show, a 1 s watchdog).
If it
cannot repair the window it calls the REQUIRED ``on_blocked`` callback first (the host uses it to pause the
session, because a hidden Stop button must never leave an agent running, INV-2/INV-3), and then hides the
window, both through Qt and directly through Win32. Fail closed.

Residual risk, stated plainly: code that calls ``widget.show()`` directly instead of ``guard.show()`` on a
window that has lost its exclusion may expose it for part of one event-loop turn before the Show filter
hides it.
Always show through the guard.
"""

from __future__ import annotations

import enum
import weakref
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QWidget

from updraft_host.overlay import winapi as w

_PASSIVE_BITS = w.WS_EX_TRANSPARENT | w.WS_EX_NOACTIVATE | w.WS_EX_TOOLWINDOW | w.WS_EX_LAYERED
_INTERACTIVE_BITS = w.WS_EX_NOACTIVATE | w.WS_EX_TOOLWINDOW

MAX_CHECK_PASSES = 3
WATCHDOG_MS = 1000
ACTIVATION_TIMEOUT_MS = 30_000


class WindowClass(enum.Enum):
    PASSIVE = "passive"
    INTERACTIVE = "interactive"


def _qt_flags(cls: WindowClass) -> Qt.WindowType:
    flags = (
        Qt.WindowType.Tool
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    if cls is WindowClass.PASSIVE:
        flags |= Qt.WindowType.WindowTransparentForInput
    return flags


def configure(widget: QWidget, cls: WindowClass) -> None:
    """Qt side only: flags and attributes. Call before the native window exists."""
    widget.setWindowFlags(_qt_flags(cls))
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    if cls is WindowClass.PASSIVE:
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def hwnd_of(widget: QWidget) -> int:
    return int(widget.winId())  # creates the native window if it does not exist yet


def verify(widget: QWidget, cls: WindowClass, *, activation_allowed: bool = False) -> list[str]:
    """Read the REAL window state and return what is wrong (empty list = good). Never trusts Qt's view."""
    problems: list[str] = []
    try:
        hwnd = hwnd_of(widget)
        style = w.get_ex_style(hwnd)
        affinity = w.get_display_affinity(hwnd)
    except w.OverlayError as exc:
        return [str(exc)]
    if affinity != w.WDA_EXCLUDEFROMCAPTURE:
        problems.append(f"not excluded from capture (affinity {affinity:#x})")
    want = _PASSIVE_BITS if cls is WindowClass.PASSIVE else _INTERACTIVE_BITS
    if activation_allowed:
        want &= ~w.WS_EX_NOACTIVATE
    for name, bit in (
        ("WS_EX_TRANSPARENT", w.WS_EX_TRANSPARENT),
        ("WS_EX_NOACTIVATE", w.WS_EX_NOACTIVATE),
        ("WS_EX_TOOLWINDOW", w.WS_EX_TOOLWINDOW),
        ("WS_EX_LAYERED", w.WS_EX_LAYERED),
    ):
        if want & bit and not style & bit:
            problems.append(f"missing {name}")
    if cls is WindowClass.INTERACTIVE and style & w.WS_EX_TRANSPARENT:
        problems.append("interactive window is click-through (Stop/Confirm would not work)")
    if not style & w.WS_EX_TOPMOST:
        problems.append("missing WS_EX_TOPMOST")
    return problems


def find_unexcluded_windows() -> list[str]:
    """Audit: every visible top-level window of THIS process that is not capture-excluded. Qt opens its own
    top-level windows (tooltips, menus, combo and completer popups) that never go through ``attach``.
    Call this after the UI is built and treat anything it returns as an INV-11 bug."""
    out: list[str] = []
    app = QApplication.instance()
    if app is None:
        return out
    for top in QApplication.topLevelWidgets():
        if not top.isVisible() or not top.internalWinId():
            continue
        if not w.is_excluded_from_capture(int(top.internalWinId())):
            out.append(f"{type(top).__name__}({top.objectName() or top.windowTitle() or '?'})")
    return out


class ProcessWindowAudit(QObject):
    """App-wide safety net: every top-level QWidget window this process shows later (tooltips, menus, combo
    and completer popups, dialogs) is excluded from capture as it appears. If that fails the window is hidden
    and ``on_blocked`` (non-blocking, it must pause the session) is told. Install once at startup.

    Limits: a popup is already on screen when its Show event arrives, so it can be visible to capture for
    that one event-loop turn; windows that are bare QWindows rather than widgets (drag pixmaps, IME, native
    dialogs) are not covered. Prefer not opening popups from overlay chrome at all."""

    def __init__(self, app: QApplication, on_blocked: Callable[[str], None]) -> None:
        super().__init__(app)
        self._on_blocked = on_blocked
        self._blocking = False
        self.excluded_count = 0
        app.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.Show or not isinstance(obj, QWidget) or not obj.isWindow():
            return False
        handle = int(obj.internalWinId())
        if not handle or w.is_excluded_from_capture(handle):
            return False
        try:
            w.exclude_from_capture(handle)
            self.excluded_count += 1
        except w.OverlayError as exc:
            self._hide(obj, handle)
            # We are inside Qt's show routine: it maps the native window after we return and believes it is
            # hidden, so hide again at the Win32 level on the next loop turns (same as OverlayGuard._block).
            QTimer.singleShot(0, lambda: self._hide(obj, handle))
            QTimer.singleShot(50, lambda: self._hide(obj, handle))
            if not self._blocking:
                self._blocking = True
                try:
                    self._on_blocked(f"top-level window could not be excluded from capture: {exc}")
                except Exception:
                    w.set_pause_event()
                finally:
                    self._blocking = False
        return False

    @staticmethod
    def _hide(widget: QWidget, handle: int) -> None:
        try:
            widget.hide()
            if w.is_window_visible(handle):
                w.hide_window(handle)
        except (RuntimeError, w.OverlayError):
            pass  # the widget or its window is already gone


class OverlayGuard(QObject):
    """Owns the overlay invariants for one widget. Create it with ``attach``."""

    blocked = Signal(str)  # also emitted when the widget had to be hidden; the argument says why

    def __init__(
        self,
        widget: QWidget,
        cls: WindowClass,
        on_blocked: Callable[[str], None],
        can_take_focus: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(widget)
        # A weak reference, not a strong one: the guard is a Qt child of the widget, so a strong reference
        # back would make a Python reference cycle, and the garbage collector would then destroy the widget
        # at an arbitrary later moment (even in the middle of another Qt call), which crashed the process.
        self._widget_ref = weakref.ref(widget)
        self.cls = cls
        self.last_block_error: Exception | None = None
        self.paused_by_fallback = (
            False  # True if on_blocked failed and we signalled the pause event ourselves
        )
        self._blocking = False
        self._hwnd = 0
        self._lost = False
        self._on_blocked = on_blocked
        self._can_take_focus = can_take_focus
        self._activation_allowed = False
        self._checking = False
        self._dirty = False
        configure(widget, cls)
        self._apply()  # raises OverlayError before anything can be shown
        widget.installEventFilter(self)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_MS)
        self._watchdog.timeout.connect(self._on_watchdog)
        self._watchdog.start()
        self._revoke = QTimer(self)
        self._revoke.setSingleShot(True)
        self._revoke.setInterval(ACTIVATION_TIMEOUT_MS)
        self._revoke.timeout.connect(self._revoke_activation)

    @property
    def widget(self) -> QWidget:
        widget = self._widget_ref()
        if widget is None:
            raise RuntimeError("the guarded widget no longer exists")
        return widget

    @property
    def activation_allowed(self) -> bool:
        return self._activation_allowed

    @property
    def blocking(self) -> bool:
        """True while the guard is in the middle of blocking (hiding) its window and telling the host."""
        return self._blocking

    def _apply(self, *, activation_allowed: bool | None = None) -> None:
        allowed = self._activation_allowed if activation_allowed is None else activation_allowed
        hwnd = hwnd_of(self.widget)
        self._hwnd = hwnd  # remembered so the window can still be hidden if the Python wrapper is lost
        bits = _PASSIVE_BITS if self.cls is WindowClass.PASSIVE else _INTERACTIVE_BITS
        remove = w.WS_EX_TRANSPARENT if self.cls is WindowClass.INTERACTIVE else 0
        if allowed:
            bits &= ~w.WS_EX_NOACTIVATE
            remove |= w.WS_EX_NOACTIVATE
        if self.cls is WindowClass.INTERACTIVE:
            # Qt has its own copy of "this window never takes focus" and ignores activateWindow() while it is
            # set, so it has to move together with WS_EX_NOACTIVATE or the user can never type in the bar.
            handle = self.widget.windowHandle()
            flag = Qt.WindowType.WindowDoesNotAcceptFocus
            if handle is not None and bool(handle.flags() & flag) == allowed:
                handle.setFlag(flag, not allowed)
        # LAYERED is added by Qt for translucent windows; adding it by hand to a window that never paints
        # through a layered surface would make it invisible, so only require it for PASSIVE.
        add = bits & ~(w.WS_EX_LAYERED if self.cls is WindowClass.INTERACTIVE else 0)
        w.set_ex_style_bits(hwnd, add=add, remove=remove)
        w.set_topmost(hwnd)  # SetWindowLongPtr cannot set TOPMOST; it needs SetWindowPos
        w.exclude_from_capture(hwnd)
        problems = verify(self.widget, self.cls, activation_allowed=allowed)
        if problems:
            raise w.OverlayError("; ".join(problems))

    def _block(self, reason: str) -> None:
        """Fail closed, once. Hide first (a window that is no longer capture-excluded must not stay up while
        host code runs), then tell the host so it pauses the session (INV-2/INV-3: the Stop button just went
        away). ``on_blocked`` must be non-blocking (set an event, no I/O). If it raises, pause directly."""
        if self._blocking:
            return
        self._blocking = True
        try:
            self._activation_allowed = False
            self._revoke.stop()
            self._force_hide()
            # If this ran inside Qt's own show routine, Qt maps the native window AFTER we returned and
            # believes it is hidden, so a plain widget.hide() later would do nothing. Hide it at the Win32
            # level again.
            QTimer.singleShot(0, self._force_hide)
            QTimer.singleShot(50, self._force_hide)
            try:
                self._on_blocked(reason)
            except Exception as exc:
                self.last_block_error = exc
                self.paused_by_fallback = w.set_pause_event()
            self.blocked.emit(reason)
        finally:
            self._blocking = False

    def _force_hide(self) -> None:
        try:
            self.widget.hide()
            handle = int(self.widget.internalWinId())
            if handle and w.is_window_visible(handle):
                w.hide_window(handle)
        except (RuntimeError, w.OverlayError):
            pass  # the widget or its window is already gone

    def reverify(self) -> list[str]:
        """Re-read the window. If it drifted (for example Qt re-created it), try to repair it once;
        if that fails, block it and report why. Returns the problems found (empty list = fine)."""
        if self._checking:
            self._dirty = True  # a change arrived while checking: look again afterwards, never drop it
            return []
        self._checking = True
        try:
            problems = self._check_once()
            passes = 1
            while self._dirty and not problems:
                if passes >= MAX_CHECK_PASSES:  # something keeps changing the window: stop trusting it
                    problems = ["window state keeps changing"]
                    self._block("; ".join(problems))
                    break
                self._dirty = False
                problems = self._check_once()
                passes += 1
            self._dirty = False
            return problems
        finally:
            self._checking = False

    def _check_once(self) -> list[str]:
        problems = verify(self.widget, self.cls, activation_allowed=self._activation_allowed)
        if not problems:
            return []
        try:
            self._apply()
            return []
        except w.OverlayError as exc:
            self._block(f"{'; '.join(problems)} ({exc})")
            return problems

    def allow_activation(self, allowed: bool) -> None:
        """Let the INTERACTIVE bar take keyboard focus so the USER can type in it. The host passes
        ``can_take_focus`` (true only while no agent action can run, INV-7) and this refuses otherwise.
        It revokes itself on hide, on losing focus and after 30 s. The flag only changes once the new
        state is verified; a failure to go back to non-activating blocks the window."""
        if self.cls is not WindowClass.INTERACTIVE:
            raise w.OverlayError("only interactive windows can take focus")
        if allowed and not self._focus_permitted():
            raise w.OverlayError("focus is not allowed while the agent may act")
        try:
            self._apply(activation_allowed=allowed)
        except w.OverlayError as exc:
            self._activation_allowed = False
            try:
                self._apply(activation_allowed=False)
            except w.OverlayError:
                pass
            self._block(f"could not change activation: {exc}")
            raise
        self._activation_allowed = allowed
        if allowed:
            self._revoke.start()
        else:
            self._revoke.stop()

    def _revoke_activation(self) -> None:
        if self._activation_allowed:
            try:
                self.allow_activation(False)
            except w.OverlayError:
                pass  # allow_activation already blocked the window

    def stop_watchdog(self) -> None:
        """For the capture self-test only: lets it hold a window un-excluded long enough to measure."""
        self._watchdog.stop()

    def _on_widget_lost(self) -> None:
        """The widget's Python wrapper is gone while its Qt object (and window) may live on: nothing can
        be checked or repaired any more, so hide the window at the Win32 level and tell the host."""
        if self._lost:
            return
        self._lost = True
        self._watchdog.stop()
        if self._hwnd:
            try:
                if w.is_window_visible(self._hwnd):
                    w.hide_window(self._hwnd)
            except w.OverlayError:
                pass
        if not self._blocking:
            self._blocking = True
            try:
                self._on_blocked("the guarded widget was lost (its owner dropped it while the window lived)")
            except Exception as exc:
                self.last_block_error = exc
                self.paused_by_fallback = w.set_pause_event()
            finally:
                self._blocking = False

    def _on_watchdog(self) -> None:
        if self._widget_ref() is None:
            self._on_widget_lost()
            return
        # If the session resumed while the bar still held keyboard focus, take it back: agent keystrokes
        # must never land in Updraft's own text field and be mistaken for user instructions (INV-7).
        try:
            if self._activation_allowed and not self._focus_permitted():
                self._revoke_activation()
        finally:  # a broken host predicate must never stop the exclusion check below
            if self.widget.isVisible():
                self.reverify()

    def _focus_permitted(self) -> bool:
        """The host's answer, with any failure of the predicate counted as 'no'."""
        if self._can_take_focus is None:
            return False
        try:
            return bool(self._can_take_focus())
        except Exception:
            return False

    def show(self) -> None:
        """Show without activating. Re-verifies first, so a drifted window is repaired or stays hidden."""
        if self.reverify():
            return
        self.widget.show()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        ref = self.__dict__.get("_widget_ref")  # absent during Python teardown; Qt may still call us
        widget = ref() if ref is not None else None
        if ref is not None and widget is None and event.type() == QEvent.Type.Show:
            self._on_widget_lost()  # a Show for a widget whose wrapper we no longer have
            return False
        if widget is None or obj is not widget:
            return False
        kind = event.type()
        if kind in (QEvent.Type.WinIdChange, QEvent.Type.Show):
            if self.widget.internalWinId():  # 0 while the window is being destroyed: never re-create it
                self.reverify()
        elif kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate) and self._activation_allowed:
            self._revoke_activation()
        return False


def attach(
    widget: QWidget,
    cls: WindowClass,
    *,
    on_blocked: Callable[[str], None],
    can_take_focus: Callable[[], bool] | None = None,
) -> OverlayGuard:
    """Configure ``widget`` as an overlay window and return its guard. Raises OverlayError on any failure.

    The guard holds only a weak reference to ``widget``: the caller owns the widget and must keep it alive.
    ``on_blocked(reason)`` is required: it runs before a failed window is hidden. For INTERACTIVE chrome
    (Stop, Confirm) it MUST pause the session. If ``attach`` raises for the command bar, do not start a
    session.
    """
    return OverlayGuard(widget, cls, on_blocked, can_take_focus)
