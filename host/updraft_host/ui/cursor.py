"""The companion cursor: a small pointer that flies to where the agent is about to act (ADR 0012, stage R4).

It is a PASSIVE overlay: click-through, never active, capture-excluded (INV-7, INV-11). It carries no
buttons and no text, so nothing here can take a click or a key. Its job is to show, before the real pointer
moves, where the agent is looking, and what it is doing: a coloured ring around the pointer's tip says
flying, working, paused, done or failed (the ring's shape and a small badge differ per state, so colour is
never the only signal).

Presentation only. Attaching the window to the overlay guard and re-verifying it is the shell's job. The
cursor never shows itself without a guard (``bind``): a window that was not made capture-safe stays hidden
(fail closed).

Coordinates. The public methods take PHYSICAL screen pixels of the virtual desktop: the same numbers the
input executor, ``SendInput``, UI Automation and screenshots use (the host is per-monitor DPI aware). The
window itself lives in Qt's logical pixels, like the orb and ``ui/placement.py``, so every frame converts
with the screen under the point (``to_logical``).

Threads. Everything runs on the Qt thread, except ``follow``, which the executor thread may call.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QHideEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

from updraft_host.overlay import window as win
from updraft_host.ui import theme
from updraft_host.ui.orb import animations_enabled

SIZE = 36  # the window, logical px
HOTSPOT = QPointF(14.0, 14.0)  # the tip of the arrow inside the window: this is where the agent "points"
RING_R = 9.5
PULSE_R = 13.0  # how far the "I am about to act here" ring grows; the window has 14 px to the left and top
BADGE_R = 5.6
BADGE_AT = QPointF(28.0, 28.0)

FRAME_MS = 16
DEFAULT_GLIDE_MS = 250
HIDE_AFTER_MS = 1200  # after the last glide, unless the agent is still working
FADE_IN_MS = 100
FADE_OUT_MS = 160
REDUCED_FADE_MS = 100  # reduced motion: the pointer jumps; only its opacity changes
PULSE_MS = 450
SPIN_MS = 50
SPIN_STEP = 24
ARC_DEGREES = 130  # the part of the ring that goes round while the agent works
IDLE_OPACITY = 0.55

Point = tuple[int, int]


class CursorState(enum.Enum):
    IDLE = "idle"  # nothing to show: hidden (a faint pointer if it is ever shown)
    FLYING = "flying"  # on its way to a target; derived while a glide runs, never stored
    WORKING = "working"  # the agent is acting or thinking: stays up
    PAUSED = "paused"  # stopped, or waiting for the user
    DONE = "done"
    ERROR = "error"


_RING_TOKEN = {
    CursorState.FLYING: "busy",
    CursorState.WORKING: "busy",
    CursorState.PAUSED: "wait",
    CursorState.DONE: "ok",
    CursorState.ERROR: "bad",
}


# ---- the path, pure ---------------------------------------------------------------------------------------


def ease_out_cubic(t: float) -> float:
    """Fast at the start, settling at the end: 0 -> 0, 1 -> 1, never decreasing."""
    t = min(max(t, 0.0), 1.0)
    return 1.0 - (1.0 - t) ** 3


def path_points(start: Point, end: Point, steps: int) -> list[Point]:
    """The ``steps`` points of a glide from ``start`` to ``end``, ease-out cubic, in whole pixels. The start
    itself is not in the list; the last point is exactly ``end``. The input executor moves the real pointer
    along the same list, so the companion and the pointer agree."""
    if steps < 1:
        return [end]
    points: list[Point] = []
    for i in range(1, steps + 1):
        e = ease_out_cubic(i / steps)
        points.append((round(start[0] + (end[0] - start[0]) * e), round(start[1] + (end[1] - start[1]) * e)))
    points[-1] = end
    return points


def steps_for(ms: int) -> int:
    """How many frames a glide of ``ms`` milliseconds takes (at least 2, so it is visibly a glide)."""
    return max(2, round(ms / FRAME_MS))


# ---- physical pixels -> logical ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScreenGeometry:
    """One screen as Qt reports it: ``logical`` is its rectangle in Qt's pixels (its top-left is its native
    position on the virtual desktop), ``ratio`` the device pixel ratio (1.25 at 125 percent scaling)."""

    logical: QRect
    ratio: float

    def native_rect(self) -> QRect:
        return QRect(
            self.logical.topLeft(),
            self.logical.size() * self.ratio,
        )


def screen_geometries() -> list[ScreenGeometry]:
    return [ScreenGeometry(s.geometry(), s.devicePixelRatio()) for s in QGuiApplication.screens()]


def to_logical(point: Point, screens: Sequence[ScreenGeometry]) -> QPointF:
    """A physical virtual-desktop pixel as a Qt logical position, using the screen it is on (the nearest one
    when it is off every screen). With no screens known, the point is returned unchanged."""
    if not screens:
        return QPointF(point[0], point[1])

    def gap(geometry: ScreenGeometry) -> int:
        rect = geometry.native_rect()
        dx = max(rect.left() - point[0], 0, point[0] - rect.right())
        dy = max(rect.top() - point[1], 0, point[1] - rect.bottom())
        return dx * dx + dy * dy

    chosen = min(screens, key=gap)
    ratio = chosen.ratio if chosen.ratio > 0 else 1.0
    origin = chosen.logical.topLeft()
    return QPointF(
        origin.x() + (point[0] - origin.x()) / ratio,
        origin.y() + (point[1] - origin.y()) / ratio,
    )


# ---- the widget -------------------------------------------------------------------------------------------


class CompanionCursor(QWidget):
    """The pointer. ``glide_to`` and ``point_at`` move it, ``set_state`` says what the agent is doing."""

    glide_finished = Signal()
    state_changed = Signal(object)  # a CursorState
    _follow_requested = Signal(object, object, int)  # crosses from the executor thread to the Qt thread

    def __init__(
        self,
        *,
        screens: Callable[[], Sequence[ScreenGeometry]] = screen_geometries,
        animations: Callable[[], bool] = animations_enabled,
    ) -> None:
        super().__init__()
        self._screens = screens
        self._animations = animations
        self._guard: win.OverlayGuard | None = None
        self._enabled = True
        self._base = CursorState.IDLE
        self._pos: Point | None = None  # physical pixels, where the tip is
        self._path: list[Point] = []
        self._index = 0
        self._gliding = False
        self._pulse_after = False
        self._pulse: float | None = None
        self._angle = 0
        self._hiding = False
        self.setObjectName("companionCursor")
        self.setFixedSize(SIZE, SIZE)
        self.setAccessibleName("Updraft pointer")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._frame = QTimer(self)
        self._frame.setInterval(FRAME_MS)
        self._frame.timeout.connect(self.advance)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(HIDE_AFTER_MS)
        self._hide_timer.timeout.connect(self._on_hide_timeout)
        self._spin = QTimer(self)
        self._spin.setInterval(SPIN_MS)
        self._spin.timeout.connect(self._spin_tick)
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._on_fade_done)
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(PULSE_MS)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pulse_anim.valueChanged.connect(self._on_pulse)
        self._pulse_anim.finished.connect(self._on_pulse_done)
        self._follow_requested.connect(self._on_follow)

    # ---- wiring -------------------------------------------------------------------------------------------

    def bind(self, guard: win.OverlayGuard) -> None:
        """Hand over the guard from ``win.attach``. Without one the cursor never shows itself (INV-11)."""
        self._guard = guard

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        """False while the shell is blocked or closing: the cursor hides at once and stays hidden."""
        self._enabled = value
        if not value:
            self.hide_now()

    # ---- what a test or a screenshot can read -------------------------------------------------------------

    @property
    def state(self) -> CursorState:
        return CursorState.FLYING if self._gliding else self._base

    @property
    def position(self) -> Point | None:
        """Where the tip is, in physical pixels; None before the first glide."""
        return self._pos

    @property
    def visible_path(self) -> tuple[Point, ...]:
        """The points of the last glide, one per frame, ending exactly on its target."""
        return tuple(self._path)

    @property
    def is_gliding(self) -> bool:
        return self._gliding

    # ---- moving -------------------------------------------------------------------------------------------

    def glide_to(self, x: int, y: int, ms: int = DEFAULT_GLIDE_MS, *, start: Point | None = None) -> None:
        """Fly to physical pixel (x, y) in ``ms`` milliseconds, ease-out. From ``start`` if given, else from
        where it is; if it was never anywhere it appears at the target. With animations off in Windows, or
        ``ms`` of 0, it jumps and fades in instead. Qt thread only."""
        end = (int(x), int(y))
        self._hide_timer.stop()
        if start is not None:
            self._pos = (int(start[0]), int(start[1]))
        origin = self._pos if self._pos is not None else end
        self._pos = origin
        self._path = [end]
        self._gliding = False
        self._frame.stop()
        if not self._present():
            self._pos = end  # nothing is shown, but the cursor still knows where the agent is
            return
        if ms <= 0 or origin == end or not self._animations():
            self._pos = end
            self._place()
            self._arrived()
            return
        self._path = path_points(origin, end, steps_for(ms))
        self._index = 0
        self._gliding = True
        self._frame.start()
        self.update()

    def point_at(self, x: int, y: int, ms: int = DEFAULT_GLIDE_MS, *, start: Point | None = None) -> None:
        """``glide_to``, then a ring that swells and fades at the target: the agent is about to act here."""
        self._pulse_after = True
        self.glide_to(x, y, ms, start=start)

    def follow(self, start: Point, end: Point, ms: int) -> None:
        """The input executor's callback: the real pointer is about to go from ``start`` to ``end`` over
        ``ms``. Safe to call from any thread; the move happens on the Qt thread."""
        self._follow_requested.emit(start, end, int(ms))

    def _on_follow(self, start: Point, end: Point, ms: int) -> None:
        if self.state not in (CursorState.WORKING, CursorState.FLYING):
            return  # stopped or finished while this was on its way to the Qt thread: show nothing
        self.glide_to(end[0], end[1], ms, start=start)

    def advance(self) -> None:
        """One frame of the glide (the frame timer calls this)."""
        if not self._gliding:
            self._frame.stop()
            return
        self._pos = self._path[self._index]
        self._index += 1
        self._place()
        if self._index >= len(self._path):
            self._arrived()

    def _arrived(self) -> None:
        self._gliding = False
        self._frame.stop()
        pulse = self._pulse_after
        self._pulse_after = False
        self._sync_spin()
        self.update()
        if pulse and self._animations():
            self._pulse_anim.stop()
            self._pulse_anim.start()
        self._arm_hide()
        self.glide_finished.emit()

    # ---- state --------------------------------------------------------------------------------------------

    def set_state(self, state: CursorState) -> None:
        """What the agent is doing. IDLE forgets the position and hides; WORKING stays up while there is a
        position; the others show the cursor where it last was, then it hides again after a moment.
        FLYING is derived from a running glide, so it counts as WORKING here."""
        if state is CursorState.FLYING:
            state = CursorState.WORKING
        changed = state is not self._base
        self._base = state
        if state is CursorState.IDLE:
            self._pos = None
            self._dismiss()
        elif self._pos is not None and self._present():
            self._sync_spin()
            self._arm_hide()
        self.update()
        if changed:
            self.state_changed.emit(state)

    def hide_now(self) -> None:
        """Hide at once, stop everything that moves. A glide that was running does not finish."""
        for timer in (self._frame, self._hide_timer, self._spin):
            timer.stop()
        self._fade.stop()
        self._pulse_anim.stop()
        self._gliding = False
        self._pulse_after = False
        self._pulse = None
        self._hiding = False
        self.hide()

    def _arm_hide(self) -> None:
        if self._gliding or self._base is CursorState.WORKING:
            self._hide_timer.stop()
        else:
            self._hide_timer.start()

    def _on_hide_timeout(self) -> None:
        if not self._gliding and self._base is not CursorState.WORKING:
            self._dismiss()

    # ---- showing and fading -------------------------------------------------------------------------------

    def _target_opacity(self) -> float:
        return IDLE_OPACITY if self._base is CursorState.IDLE else 1.0

    def _present(self) -> bool:
        """Show the window where the cursor is, through the guard only. False when it cannot be shown."""
        guard = self._guard
        if guard is None or not self._enabled or self._pos is None:
            return False
        self._hiding = False
        self._place()
        was_visible = self.isVisible()
        if not was_visible:
            self.setWindowOpacity(0.0)
        guard.show()
        if not self.isVisible():
            return False
        self._fade_to(self._target_opacity(), FADE_IN_MS if self._animations() else REDUCED_FADE_MS)
        return True

    def _dismiss(self) -> None:
        """Fade out, then hide. Instant when nothing is showing."""
        self._hide_timer.stop()
        self._spin.stop()
        if not self.isVisible():
            self.hide_now()
            return
        self._frame.stop()
        self._gliding = False
        self._hiding = True
        self._fade_to(0.0, FADE_OUT_MS if self._animations() else REDUCED_FADE_MS)

    def _fade_to(self, target: float, ms: int) -> None:
        self._fade.stop()
        current = self.windowOpacity()
        if ms <= 0 or abs(current - target) < 0.01:
            self.setWindowOpacity(target)
            self._on_fade_done()
            return
        self._fade.setStartValue(current)
        self._fade.setEndValue(target)
        self._fade.setDuration(ms)
        self._fade.start()

    def _on_fade(self, value: object) -> None:
        if isinstance(value, float):
            self.setWindowOpacity(value)

    def _on_fade_done(self) -> None:
        if self._hiding:
            self._hiding = False
            self.hide()
            self._spin.stop()

    def _place(self) -> None:
        if self._pos is None:
            return
        at = to_logical(self._pos, self._screens())
        self.move(round(at.x() - HOTSPOT.x()), round(at.y() - HOTSPOT.y()))

    # ---- animation of the ring ----------------------------------------------------------------------------

    def _sync_spin(self) -> None:
        if self.state is CursorState.WORKING and self.isVisible() and self._animations():
            self._spin.start()
        else:
            self._spin.stop()

    def _spin_tick(self) -> None:
        self._angle = (self._angle + SPIN_STEP) % 360
        self.update()

    def _on_pulse(self, value: object) -> None:
        if isinstance(value, float):
            self._pulse = value
            self.update()

    def _on_pulse_done(self) -> None:
        self._pulse = None
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._sync_spin()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._spin.stop()

    # ---- painting -----------------------------------------------------------------------------------------

    @staticmethod
    def _arrow() -> QPainterPath:
        """The pointer, tip at the origin (the classic shape, 12 x 19)."""
        path = QPainterPath(QPointF(0.0, 0.0))
        for x, y in ((0.0, 16.6), (4.1, 12.8), (6.9, 19.0), (9.7, 17.8), (6.9, 11.7), (12.1, 11.7)):
            path.lineTo(x, y)
        path.closeSubpath()
        return path

    def _ring_colour(self, t: theme.Tokens) -> QColor | None:
        token = _RING_TOKEN.get(self.state)
        return None if token is None else QColor(getattr(t, token))

    def paintEvent(self, event: QPaintEvent) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        state = self.state
        colour = self._ring_colour(t)
        if colour is not None:
            self._paint_ring(p, t, state, colour)
        if self._pulse is not None:
            self._paint_pulse(p, colour or QColor(t.busy))
        self._paint_arrow(p, t)
        if state in (CursorState.PAUSED, CursorState.DONE, CursorState.ERROR) and colour is not None:
            self._paint_badge(p, t, state, colour)
        p.end()

    def _paint_ring(self, p: QPainter, t: theme.Tokens, state: CursorState, colour: QColor) -> None:
        box = QRectF(HOTSPOT.x() - RING_R, HOTSPOT.y() - RING_R, 2 * RING_R, 2 * RING_R)
        p.setBrush(Qt.BrushStyle.NoBrush)
        halo = QColor(t.surface)  # keeps the ring readable on any page, light or dark
        halo.setAlphaF(0.85)
        p.setPen(QPen(halo, 4.4))
        p.drawEllipse(HOTSPOT, RING_R, RING_R)
        pen = QPen(colour, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        if state is CursorState.WORKING:
            track = QColor(colour)
            track.setAlphaF(0.38)
            p.setPen(QPen(track, 2.0))
            p.drawEllipse(HOTSPOT, RING_R, RING_R)
            p.setPen(pen)
            p.drawArc(box, -self._angle * 16, -ARC_DEGREES * 16)
            return
        if state is CursorState.FLYING:  # a faint disc: the pointer is locked on and moving
            fill = QColor(colour)
            fill.setAlphaF(0.16)
            p.setBrush(fill)
            p.setPen(pen)
            p.drawEllipse(HOTSPOT, RING_R, RING_R)
            return
        if state is CursorState.PAUSED:  # round dots: a ring that is waiting, not moving
            pen.setWidthF(2.4)
            pen.setDashPattern([0.01, 1.9])
        p.setPen(pen)
        p.drawEllipse(HOTSPOT, RING_R, RING_R)

    def _paint_pulse(self, p: QPainter, colour: QColor) -> None:
        progress = self._pulse if self._pulse is not None else 0.0
        radius = RING_R + (PULSE_R - RING_R) * progress
        ring = QColor(colour)
        ring.setAlphaF(0.75 * (1.0 - progress))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(ring, 2.0))
        p.drawEllipse(HOTSPOT, radius, radius)

    def _paint_arrow(self, p: QPainter, t: theme.Tokens) -> None:
        arrow = self._arrow().translated(HOTSPOT)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if t.shadow_alpha > 0:  # a soft edge, so the pointer lifts off a page of its own colour
            for width, alpha in ((5.0, 0.10), (3.4, 0.16)):
                shade = QColor(0, 0, 0)
                shade.setAlphaF(alpha)
                pen = QPen(shade, width)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPath(arrow.translated(0.0, 1.0))
        outline = QPen(t.surface, 1.6)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(outline)
        p.setBrush(t.solid)
        p.drawPath(arrow)

    @staticmethod
    def _paint_badge(p: QPainter, t: theme.Tokens, state: CursorState, colour: QColor) -> None:
        p.save()
        p.translate(BADGE_AT)
        p.setPen(QPen(t.surface, 1.4))
        p.setBrush(colour)
        p.drawEllipse(QPointF(0.0, 0.0), BADGE_R, BADGE_R)
        pen = QPen(t.surface, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if state is CursorState.PAUSED:
            p.drawLine(QPointF(-1.5, -2.2), QPointF(-1.5, 2.2))
            p.drawLine(QPointF(1.5, -2.2), QPointF(1.5, 2.2))
        elif state is CursorState.DONE:
            p.drawPolyline([QPointF(-2.4, 0.1), QPointF(-0.7, 1.8), QPointF(2.5, -1.8)])
        else:
            p.drawLine(QPointF(-2.0, -2.0), QPointF(2.0, 2.0))
            p.drawLine(QPointF(-2.0, 2.0), QPointF(2.0, -2.0))
        p.restore()


# ---- factories for the QA matrix --------------------------------------------------------------------------


def _cursor_in(state: CursorState) -> CompanionCursor:
    cursor = CompanionCursor(animations=lambda: False)
    cursor._base = state
    cursor._pos = (0, 0)
    return cursor


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix: the pointer on its way (nothing but the pointer and a plain ring)."""
    cursor = _cursor_in(CursorState.WORKING)
    cursor._gliding = True
    return cursor


def build_working(scenario: object) -> QWidget:
    return _cursor_in(CursorState.WORKING)


def build_paused(scenario: object) -> QWidget:
    return _cursor_in(CursorState.PAUSED)


def build_done(scenario: object) -> QWidget:
    return _cursor_in(CursorState.DONE)


def build_error(scenario: object) -> QWidget:
    return _cursor_in(CursorState.ERROR)
