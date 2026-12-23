"""The orb: a small round always-on-top window that stays on screen when the panel is collapsed.

It is the way back after Minimise, and, while the agent can act, the place Stop lives (INV-3). It shows what
Updraft is doing as a ring and a mark (the shape differs per state, so colour is never the only signal),
drags like a desktop pet, and a click that is not a drag asks the host to open the panel.

Presentation and input only. Placement, snapping, saving the position and the capture-exclusion guard are the
shell's job. The orb never takes keyboard focus (INV-7): it is a non-activating overlay window, and the
shell hands its guard a focus rule that always says no.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QWidget

from updraft_host.ui import theme
from updraft_host.ui.command_bar import BarState, BarStrings
from updraft_host.ui.dragmove import DragMove

SIZE = 64  # the disc widget, including a few px of soft edge; the orb you see is about 56
BACKING_R = 28.0
RING_R = 25.5
DISC_R = 22.0
SPIN_MS = 50
SPIN_STEP = 22  # degrees per tick

# Which marks are drawn, per state.
_RING = {
    BarState.IDLE: None,
    BarState.LISTENING: "ok",
    BarState.THINKING: "busy",
    BarState.ACTING: "busy",
    BarState.AWAITING_REVIEW: "wait",
    BarState.PAUSED: "wait",
    BarState.DONE: "ok",
    BarState.ERROR: "bad",
    BarState.OFFLINE: "muted",
}
_SPINNING = {BarState.THINKING: 100, BarState.ACTING: 250}  # arc length in degrees


def animations_enabled() -> bool:
    """False when Windows' animation effects are off: the spinner then stays still."""
    if sys.platform != "win32":
        return True
    value = ctypes.c_int(1)
    spi_get_client_area_animation = 0x1042
    ok = ctypes.WinDLL("user32").SystemParametersInfoW(
        spi_get_client_area_animation, 0, ctypes.byref(value), 0
    )
    return bool(value.value) if ok else True


class _Disc(QAbstractButton):
    """The round part. A click (press and release without moving) emits ``clicked``; a drag moves the orb."""

    drag_finished = Signal()
    dragged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._state = BarState.IDLE
        self._angle = 0
        self._keyboard_focus = False
        self.setObjectName("orbDisc")
        self.setFixedSize(SIZE, SIZE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.drag = DragMove(self)
        self.drag.on_step = self.dragged.emit
        self._spin = QTimer(self)
        self._spin.setInterval(SPIN_MS)
        self._spin.timeout.connect(self._tick)

    def sizeHint(self) -> QSize:
        return QSize(SIZE, SIZE)

    def set_state(self, state: BarState) -> None:
        self._state = state
        self._sync_spin()
        self.update()

    def _sync_spin(self) -> None:
        if self._state in _SPINNING and self.isVisible() and animations_enabled():
            self._spin.start()
        else:
            self._spin.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + SPIN_STEP) % 360
        self.update()

    def focusInEvent(self, event: QFocusEvent) -> None:
        # A ring for the keyboard only: a window being activated, or a click, is not a reason to draw one.
        keys = (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        self._keyboard_focus = event.reason() in keys
        super().focusInEvent(event)

    def show_keyboard_focus(self) -> None:
        """Tab with nothing else to go to still means "the keyboard is here": show where."""
        self._keyboard_focus = True
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self._keyboard_focus = False
        super().focusOutEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._sync_spin()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._spin.stop()

    def _inside(self, pos: QPointF) -> bool:
        centre = QPointF(self.width() / 2, self.height() / 2)
        delta = pos - centre
        return delta.x() ** 2 + delta.y() ** 2 <= BACKING_R**2

    def hitButton(self, pos: QPoint) -> bool:
        return self._inside(QPointF(pos))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._inside(event.position()) and self.drag.press(event):
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.drag.move(event)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        was_press = self.drag._press is not None
        if self.drag.release(event):
            self.drag_finished.emit()
        elif was_press and self._inside(event.position()):
            self.clicked.emit()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        p.setPen(Qt.PenStyle.NoPen)
        if t.shadow_alpha > 0:  # a soft edge in the spare pixels: depth without a window margin effect
            for i, r in enumerate((31.5, 30.5, 29.5, 28.8)):
                shade = QColor(0, 0, 0)
                shade.setAlphaF(t.shadow_alpha * 0.22 * (1 + i * 0.35))
                p.setBrush(shade)
                p.drawEllipse(c + QPointF(0, 1.5), r, r)
        p.setPen(QPen(t.border, 1.0))
        p.setBrush(t.surface)
        p.drawEllipse(c, BACKING_R, BACKING_R)

        state = self._state
        colour = self._ring_colour(t)
        if colour is not None:
            self._paint_ring(p, c, state, colour)

        hovered = self.underMouse()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.solid_hover if hovered else t.solid)
        p.drawEllipse(c, DISC_R, DISC_R)
        self._paint_mark(p, c, state, t.solid_text)

        if self.hasFocus() and self._keyboard_focus:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(t.ring, 2.0))
            p.drawEllipse(c, 30.6, 30.6)
        p.end()

    def _ring_colour(self, t: theme.Tokens) -> QColor | None:
        name = _RING[self._state]
        return None if name is None else QColor(getattr(t, name))

    def _paint_ring(self, p: QPainter, c: QPointF, state: BarState, colour: QColor) -> None:
        pen = QPen(colour, 2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        box = QRectF(c.x() - RING_R, c.y() - RING_R, 2 * RING_R, 2 * RING_R)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if state in _SPINNING:
            # A faint full track, and an arc that goes round while the agent works.
            track = QColor(colour)
            track.setAlphaF(0.28)
            p.setPen(QPen(track, 2.6))
            p.drawEllipse(c, RING_R, RING_R)
            p.setPen(pen)
            p.drawArc(box, -self._angle * 16, -_SPINNING[state] * 16)
            return
        if state in (BarState.AWAITING_REVIEW, BarState.OFFLINE):
            pen.setStyle(Qt.PenStyle.DotLine)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(pen)
        p.drawEllipse(c, RING_R, RING_R)

    @staticmethod
    def _paint_mark(p: QPainter, c: QPointF, state: BarState, ink: QColor) -> None:
        p.save()
        p.translate(c)
        pen = QPen(ink, 2.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if state is BarState.PAUSED:
            p.drawLine(QPointF(-4.5, -7), QPointF(-4.5, 7))
            p.drawLine(QPointF(4.5, -7), QPointF(4.5, 7))
        elif state is BarState.DONE:
            p.drawPolyline([QPointF(-8, 0.5), QPointF(-2.5, 6), QPointF(8.5, -6)])
        elif state is BarState.ERROR:
            p.drawLine(QPointF(-6.5, -6.5), QPointF(6.5, 6.5))
            p.drawLine(QPointF(-6.5, 6.5), QPointF(6.5, -6.5))
        elif state is BarState.LISTENING:
            p.drawRoundedRect(QRectF(-3.6, -9, 7.2, 12.5), 3.6, 3.6)
            p.drawArc(QRectF(-7.5, -7.5, 15, 15), 180 * 16, 180 * 16)
            p.drawLine(QPointF(0, 7.5), QPointF(0, 10))
        else:  # the arrow of the tray icon: up and away
            p.drawLine(QPointF(0, 8), QPointF(0, -8))
            p.drawPolyline([QPointF(-6.5, -1.5), QPointF(0, -8), QPointF(6.5, -1.5)])
        p.restore()


class Orb(QWidget):
    clicked = Signal()  # a click that was not a drag: open the panel
    stop_requested = Signal()
    moved = Signal()  # while it is dragged
    drag_finished = Signal()  # dropped: the shell snaps it to an edge and saves the place

    def __init__(self, strings: BarStrings | None = None) -> None:
        super().__init__()
        self._strings = strings or BarStrings()
        self._state = BarState.IDLE
        self._can_act = False
        self._side = "right"  # which side of the disc Stop sits on
        self.setObjectName("orb")
        # The sides are physical (Stop opens towards the middle of the screen), so never mirrored for RTL.
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground, True
        )  # round, with no square behind it

        self.disc = _Disc()
        self.disc.setAccessibleDescription("Open Updraft")
        self.disc.clicked.connect(self.clicked)
        self.disc.dragged.connect(self.moved)
        self.disc.drag_finished.connect(self.drag_finished)

        # The same Stop as the panel's: a solid pill with the stop mark and the word.
        self.stop = theme.PillButton(self._strings.stop, kind=theme.Kind.SOLID, icon=theme.Icon.STOP)
        self.stop.setObjectName("orbStop")
        self.stop.setAccessibleName(self._strings.stop)
        self.stop.clicked.connect(self.stop_requested)
        self.stop.hide()

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(0)
        self._fill_row()
        self.set_state(BarState.IDLE)
        self.adjustSize()
        self._layout_now()

    def _fill_row(self) -> None:
        for widget in (self.disc, self.stop):
            self._row.removeWidget(widget)
        order = (self.disc, self.stop) if self._side == "right" else (self.stop, self.disc)
        for widget in order:
            self._row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

    @property
    def state(self) -> BarState:
        return self._state

    @property
    def can_act(self) -> bool:
        return self._can_act

    def set_state(self, state: BarState) -> None:
        self._state = state
        label = self._strings.label_for(state)
        self.disc.setAccessibleName(f"Updraft, {label}")
        self.disc.set_state(state)

    def _layout_now(self) -> None:
        """Lay the children out for the window's current size, at once. A window that was never shown does
        not re-run its layout when it is resized, so positions would be stale."""
        self._row.invalidate()
        self._row.setGeometry(self.rect())

    def focusNextPrevChild(self, next: bool) -> bool:
        self.disc.show_keyboard_focus()
        return super().focusNextPrevChild(next)

    def disc_offset(self) -> QPoint:
        """Where the disc sits inside the window (the Stop pill may be on its left)."""
        self._layout_now()
        return self.disc.pos()

    def set_stop_side(self, side: str) -> None:
        if side not in ("left", "right") or side == self._side:
            return
        self._side = side
        self._fill_row()
        self._resize_around_disc(self._can_act)

    def set_can_act(self, can_act: bool) -> None:
        """Show Stop beside the disc (the agent can act, or may soon) or take it away (nothing to stop).
        The disc stays exactly where it is on screen."""
        if can_act == self._can_act:
            return
        self._can_act = can_act
        self._resize_around_disc(can_act)

    def _resize_around_disc(self, show_stop: bool) -> None:
        anchor = self.disc.mapToGlobal(QPoint(0, 0)) if self.isVisible() else None
        self.stop.setVisible(show_stop)
        self._row.invalidate()
        self.adjustSize()
        self._layout_now()
        if anchor is not None:
            frame = self.geometry().topLeft() - self.pos()  # zero for a frameless window; kept honest
            self.move(anchor - self.disc.pos() - frame)


def _orb_for(scenario: object, state: BarState, *, can_act: bool) -> Orb:
    from updraft_host.ui.command_bar import _strings_for

    orb = Orb(_strings_for(scenario))
    orb.set_state(state)
    orb.set_can_act(can_act)
    return orb


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix: the orb at rest."""
    return _orb_for(scenario, BarState.IDLE, can_act=False)


def build_working(scenario: object) -> QWidget:
    """Factory for the QA matrix: the agent is working, so Stop sits beside the orb."""
    return _orb_for(scenario, BarState.ACTING, can_act=True)


def build_needs_you(scenario: object) -> QWidget:
    """Factory for the QA matrix: a review is waiting; the orb shows it and still carries Stop."""
    return _orb_for(scenario, BarState.AWAITING_REVIEW, can_act=True)
