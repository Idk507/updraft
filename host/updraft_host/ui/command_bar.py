"""The command bar: the small floating panel where the user types or speaks to Updraft.

Draft built to docs/ui/design-spec.md. It owns presentation and input only; it never talks to the engine or
to Windows. Placement (top centre, snap to corners, hover X) and window flags are applied by the host shell.

Rules enforced here:
- Stop is always visible and enabled, in every state (INV-3).
- A single Esc never clears what the user typed; Esc twice within one second asks to stop (INV-3).
- Every control has an accessible name and a Tab stop; colour comes from `theme` tokens only.
- The line for agent output has reserved space: new text never resizes the bar or moves Stop.

Look: one opaque rounded card that fills the window (the corners outside it are transparent). Controls are
direct children of the bar, so `stop.geometry()` is relative to the window, which the host's Stop check needs.

The Esc handling here is only a fallback for when the bar happens to have keyboard focus, which it normally
does not. The real hard stop is the guard process's global hook (INV-3); this widget does not replace it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from updraft_host.ui import style, theme

DOUBLE_ESC_SECONDS = 1.0
MIN_TARGET = 32
CORNER_RADIUS = 28
MIN_INPUT_WIDTH = 320


class BarState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    AWAITING_REVIEW = "awaiting_review"
    PAUSED = "paused"
    DONE = "done"
    ERROR = "error"
    OFFLINE = "offline"


@dataclass(frozen=True)
class BarStrings:
    placeholder: str = "Ask Updraft to do something"
    input_name: str = "Command"
    mic: str = "Mic"
    mic_name: str = "Microphone"
    stop: str = "Stop"
    minimize_name: str = "Minimize"
    states: tuple[tuple[BarState, str], ...] = (
        (BarState.IDLE, "Ready"),
        (BarState.LISTENING, "Listening"),
        (BarState.THINKING, "Thinking"),
        (BarState.ACTING, "Working"),
        (BarState.AWAITING_REVIEW, "Waiting for you"),
        (BarState.PAUSED, "Paused"),
        (BarState.DONE, "Done"),
        (BarState.ERROR, "Something went wrong"),
        (BarState.OFFLINE, "Not connected"),
    )

    def label_for(self, state: BarState) -> str:
        return dict(self.states)[state]


class _StatusDot(QWidget):
    """A small mark before the status word. Each state has its own shape, so hue is never the only signal.
    Decorative for assistive technology: the status label next to it says the same thing in words."""

    def __init__(self) -> None:
        super().__init__()
        self._state = BarState.IDLE
        self.setFixedSize(12, 12)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_state(self, state: BarState) -> None:
        self._state = state
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        t = theme.current()
        colour: QColor = {
            BarState.IDLE: t.ok,
            BarState.LISTENING: t.ok,
            BarState.THINKING: t.busy,
            BarState.ACTING: t.busy,
            BarState.AWAITING_REVIEW: t.wait,
            BarState.PAUSED: t.wait,
            BarState.DONE: t.ok,
            BarState.ERROR: t.bad,
            BarState.OFFLINE: t.muted,
        }[self._state]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(6, 6)
        line = QPen(colour, 1.8)
        line.setCapStyle(Qt.PenCapStyle.RoundCap)
        line.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        state = self._state
        if state in (BarState.IDLE, BarState.LISTENING, BarState.ACTING, BarState.AWAITING_REVIEW):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            r = {BarState.IDLE: 4.0, BarState.ACTING: 4.5}.get(state, 2.8)
            p.drawEllipse(QPointF(0, 0), r, r)
            if state in (BarState.LISTENING, BarState.AWAITING_REVIEW):
                p.setBrush(Qt.BrushStyle.NoBrush)
                ring = QPen(colour, 1.3)
                if state is BarState.AWAITING_REVIEW:
                    ring.setStyle(Qt.PenStyle.DotLine)
                p.setPen(ring)
                p.drawEllipse(QPointF(0, 0), 5.2, 5.2)
        else:
            p.setPen(line)
            if state is BarState.THINKING:
                p.drawArc(QRectF(-4.5, -4.5, 9, 9), 40 * 16, 280 * 16)
            elif state is BarState.PAUSED:
                p.drawLine(QPointF(-2.2, -3.8), QPointF(-2.2, 3.8))
                p.drawLine(QPointF(2.2, -3.8), QPointF(2.2, 3.8))
            elif state is BarState.DONE:
                p.drawPolyline([QPointF(-4.2, 0.2), QPointF(-1.2, 3.2), QPointF(4.3, -3)])
            elif state is BarState.ERROR:
                p.drawLine(QPointF(-3.5, -3.5), QPointF(3.5, 3.5))
                p.drawLine(QPointF(-3.5, 3.5), QPointF(3.5, -3.5))
            else:  # offline
                p.drawEllipse(QPointF(0, 0), 4.5, 4.5)
        p.end()


class _MessageLabel(QLabel):
    """One line of agent output. It asks for no width and a fixed height, and elides to whatever it is given,
    so its text can never change the bar's layout. The full text is kept for assistive technology."""

    def __init__(self) -> None:
        super().__init__()
        self._full = ""
        self.setObjectName("barMessage")
        self.setTextFormat(Qt.TextFormat.PlainText)  # agent output is data; never render it as markup
        self.setProperty("muted", True)
        self.setFont(theme.font(self.font(), 12))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(max(18, self.fontMetrics().height() + 2))

    def set_full_text(self, text: str) -> None:
        self._full = " ".join(text.split())
        self.setAccessibleName(self._full)
        self.setAccessibleDescription(self._full)
        self._elide()

    def _elide(self) -> None:
        width = max(0, self.contentsRect().width())
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._elide()

    def sizeHint(self) -> QSize:
        return QSize(0, self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.height())


class CommandBar(QWidget):
    submitted = Signal(str)
    stop_requested = Signal()
    mic_toggled = Signal(bool)
    minimize_requested = Signal()

    def __init__(
        self,
        strings: BarStrings | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__()
        self._strings = strings or BarStrings()
        self._clock = clock
        self._last_escape: float | None = None
        self._state = BarState.IDLE
        self.setObjectName("commandBar")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # for the rounded corners only

        self._dot = _StatusDot()
        self.status = QLabel()
        self.status.setObjectName("barStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setFont(theme.font(self.status.font(), 12, QFont.Weight.DemiBold))
        self.status.setAccessibleName(self._strings.label_for(BarState.IDLE))
        self.message = _MessageLabel()

        self.input = QLineEdit()
        self.input.setObjectName("barInput")
        self.input.setAccessibleName(self._strings.input_name)
        self.input.setPlaceholderText(self._strings.placeholder)
        self.input.setFont(theme.font(self.input.font(), 14))
        self.input.setFixedHeight(theme.BODY_HEIGHT + 2 * theme.RING_SPACE)
        # Wide enough for the whole placeholder in any language (padding 14+14, border 2+2, a little slack).
        self.input.setMinimumWidth(
            max(MIN_INPUT_WIDTH, self.input.fontMetrics().horizontalAdvance(self._strings.placeholder) + 48)
        )
        self.input.returnPressed.connect(self._submit)

        # Mic and minimise are icon-only circles; their words live in the accessible name and description.
        self.mic = self._button("", "barMic", self._strings.mic_name, theme.Kind.NEUTRAL, theme.Icon.MIC)
        self.mic.setAccessibleDescription(self._strings.mic)
        self.mic.setCheckable(True)
        self.mic.toggled.connect(self.mic_toggled)

        self.stop = self._button(
            self._strings.stop, "barStop", self._strings.stop, theme.Kind.SOLID, theme.Icon.STOP
        )
        self.stop.clicked.connect(self.stop_requested)

        self.minimize = self._button(
            "", "barMinimize", self._strings.minimize_name, theme.Kind.GHOST, theme.Icon.MINIMIZE
        )
        self.minimize.clicked.connect(self.minimize_requested)

        controls = QHBoxLayout()
        controls.setSpacing(3)  # each button already carries RING_SPACE around its body
        controls.addWidget(self.input, 1)
        controls.addSpacing(3)
        for button in (self.mic, self.stop, self.minimize):
            controls.addWidget(button)

        line = QHBoxLayout()
        line.setContentsMargins(17, 0, 20, 0)
        line.setSpacing(6)
        line.addWidget(self._dot)
        line.addWidget(self.status)
        line.addSpacing(6)
        line.addWidget(self.message, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 8)
        layout.setSpacing(2)
        layout.addLayout(controls)
        layout.addLayout(line)
        self.answer = QLabel()
        self.answer.setObjectName("barAnswer")
        self.answer.setTextFormat(Qt.TextFormat.PlainText)  # agent output is data; never render it as markup
        self.answer.setFont(theme.font(self.answer.font(), 13))
        self.answer.setWordWrap(True)
        self.answer.setContentsMargins(17, 4, 20, 8)
        self.answer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.answer.setVisible(False)
        layout.addWidget(self.answer)
        style.apply(self)
        self.set_state(BarState.IDLE)

    @staticmethod
    def _button(
        text: str, object_name: str, accessible_name: str, kind: theme.Kind, icon: theme.Icon
    ) -> theme.PillButton:
        button = theme.PillButton(text, kind=kind, icon=icon)
        button.setObjectName(object_name)
        button.setAccessibleName(accessible_name)
        return button

    def set_message(self, text: str) -> None:
        """Show one line of agent output; empty text clears it. Long text is elided, in reserved space."""
        self.message.set_full_text(text)

    def set_answer(self, text: str) -> None:
        """Show what a finished task found out, on as many lines as it needs; empty text hides it again."""
        text = text.strip()
        if len(text) > 700:
            text = text[:697] + "..."
        self.answer.setText(text)
        self.answer.setVisible(bool(text))
        if (layout := self.layout()) is not None:
            layout.activate()
        self.adjustSize()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            style.apply(self)  # the user switched light, dark or high contrast while we were open
            self.update()
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        theme.paint_card(self, CORNER_RADIUS)

    @property
    def state(self) -> BarState:
        return self._state

    def set_state(self, state: BarState) -> None:
        self._state = state
        label = self._strings.label_for(state)
        self.status.setText(label)
        self.status.setAccessibleName(label)
        self.status.setAccessibleDescription(state.value)
        self._dot.set_state(state)
        # The user may always type; only offline cannot accept a command.
        self.input.setEnabled(state is not BarState.OFFLINE)
        # Stop is never disabled. It does nothing harmful when idle, and it must work when it matters.
        self.stop.setEnabled(True)

    def _submit(self) -> None:
        text = self.input.text().strip()
        if text:
            self.submitted.emit(text)
            self.input.clear()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            now = self._clock()
            if self._last_escape is not None and now - self._last_escape <= DOUBLE_ESC_SECONDS:
                self._last_escape = None
                self.stop_requested.emit()
            else:
                self._last_escape = now
            event.accept()  # a draft is never cleared by Esc
            return
        super().keyPressEvent(event)


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix: every visible string goes through scenario.t()."""
    t = scenario.t  # type: ignore[attr-defined]
    defaults = BarStrings()
    strings = BarStrings(
        placeholder=t(defaults.placeholder),
        input_name=defaults.input_name,
        mic=t(defaults.mic),
        mic_name=defaults.mic_name,
        stop=t(defaults.stop),
        minimize_name=defaults.minimize_name,
        states=tuple((s, t(label)) for s, label in defaults.states),
    )
    bar = CommandBar(strings)
    bar.set_message(t("Clicking Save"))  # so the agent-output line is checked too
    return bar
