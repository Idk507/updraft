"""The command bar: the small floating panel where the user types or speaks to Updraft.

Built to docs/ui/design-spec.md. It owns presentation and input only; it never talks to the engine or
to Windows. Placement (next to the orb, or where the user left it) and window flags are applied by the host
shell. The panel is compact and can be moved: press on the grip at the top, or on any part of the card that
is not a control, and drag. Minimise means "collapse to the orb" (the orb is always the way back).

Rules enforced here:
- Stop is always visible and enabled, in every state (INV-3). Only its emphasis changes with the state.
- A single Esc never clears what the user typed (while idle it folds the panel away to the orb); Esc twice
  within one second asks to stop (INV-3).
- Every control has an accessible name and a Tab stop; colour comes from `theme` tokens only.
- The area for agent output has reserved space for three lines: new text never resizes the bar or moves Stop.
- An answer opens below the controls, so it never moves Stop either.

Look: one opaque rounded card that fills the window (the corners outside it are transparent), laid out as a
composer: the text field on top, status and controls on the row below. Controls are direct children of the
bar, so `stop.geometry()` is relative to the window, which the host's Stop check needs.

The Esc handling here is only a fallback for when the bar happens to have keyboard focus, which it normally
does not. The real hard stop is the guard process's global hook (INV-3); this widget does not replace it.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QShowEvent,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from updraft_host.ui import style, theme
from updraft_host.ui.answer_view import AnswerView
from updraft_host.ui.dragmove import DragMove

DOUBLE_ESC_SECONDS = 1.0
MIN_TARGET = 32
BAR_WIDTH = 440  # compact: the panel is not allowed to cover the screen
MESSAGE_LINES = 3
ANSWER_MAX_HEIGHT = 220  # taller answers scroll inside the panel
COPIED_MS = 1500
GRIP_HEIGHT = 16

# Margins of the card. With the 2 px border and 6 px padding of the text field, text starts at x = 20.
EDGE_LEFT = 12
EDGE_RIGHT = 10
TEXT_INSET = 8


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


# Something is going on that Stop would end: Stop is the loudest control. Otherwise it is a quiet outline.
_BUSY = frozenset({BarState.LISTENING, BarState.THINKING, BarState.ACTING, BarState.AWAITING_REVIEW})


@dataclass(frozen=True)
class BarStrings:
    placeholder: str = "Ask Updraft to do something"
    input_name: str = "Command"
    mic: str = "Mic"
    mic_name: str = "Microphone"
    stop: str = "Stop"
    minimize_name: str = "Minimize"
    send_name: str = "Send"
    answer_name: str = "Answer"
    copy: str = "Copy"
    copied: str = "Copied"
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


class _Grip(QWidget):
    """The handle at the top of the panel. It only paints and shows the move cursor: the press goes on to the
    panel, which does the dragging, so a drag that starts anywhere on the card behaves the same."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(GRIP_HEIGHT)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.current().outline)
        w, h = 32.0, 4.0
        p.drawRoundedRect(QRectF((self.width() - w) / 2, (self.height() - h) / 2 + 2, w, h), h / 2, h / 2)
        p.end()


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


def _wrap(text: str, font: QFont, width: int, max_lines: int) -> list[str]:
    """``text`` broken into at most ``max_lines`` lines of ``width``. Words longer than a line are broken too.
    Only when there is more than fits does the last line end in an ellipsis."""
    if not text or width <= 0:
        return []
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    spans: list[tuple[int, int]] = []
    layout.beginLayout()
    while len(spans) <= max_lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    units = text.encode("utf-16-le")  # Qt counts in UTF-16 code units

    def cut(start: int, end: int | None = None) -> str:
        return units[2 * start : None if end is None else 2 * end].decode("utf-16-le", "replace")

    if len(spans) <= max_lines:
        return [cut(start, start + length).strip() for start, length in spans]
    head = [cut(start, start + length).strip() for start, length in spans[: max_lines - 1]]
    rest = cut(spans[max_lines - 1][0])
    return [*head, QFontMetrics(font).elidedText(rest, Qt.TextElideMode.ElideRight, width)]


class _MessageLabel(QLabel):
    """Up to three lines of agent output. It asks for no width and lives in space the bar has reserved, so its
    text can never change the bar's layout. The full text is kept for assistive technology."""

    def __init__(self) -> None:
        super().__init__()
        self._full = ""
        self._reserved = 0  # lines of height held; grows with the text, shrinks only on `release`
        self.setObjectName("barMessage")
        self.setTextFormat(Qt.TextFormat.PlainText)  # agent output is data; never render it as markup
        self.setProperty("muted", True)
        # Tabular figures: "Running for 2m 31s" changes every second and must not jiggle.
        self.setFont(theme.tabular(theme.font(self.font(), theme.META_PX)))
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(0)

    def max_height(self) -> int:
        return MESSAGE_LINES * self.fontMetrics().lineSpacing() + 2

    def set_full_text(self, text: str) -> None:
        self._full = " ".join(text.split())
        self.setAccessibleName(self._full)
        self.setAccessibleDescription(self._full)
        self._fit()

    def release(self) -> None:
        """Give back lines held for earlier, longer messages. Called when the state changes."""
        self._reserved = 0
        self._fit()

    def set_strong(self, strong: bool) -> None:
        if bool(self.property("muted")) is strong:
            self.setProperty("muted", not strong)
            self.style().unpolish(self)
            self.style().polish(self)

    def _fit(self) -> None:
        # A few px less than the width, so QLabel's own word wrap never re-breaks a line that was measured.
        lines = _wrap(self._full, self.font(), self.contentsRect().width() - 4, MESSAGE_LINES)
        self.setText("\n".join(lines))
        # A progress message that flips between one line and two must not make the text above it hop.
        self._reserved = max(self._reserved, len(lines)) if lines else 0
        height = self._reserved * self.fontMetrics().lineSpacing() + 2 if lines else 0
        self.setFixedHeight(min(height, self.max_height()))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._reserved = 0
            self._fit()

    def sizeHint(self) -> QSize:
        return QSize(0, self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.height())


class CommandBar(QWidget):
    submitted = Signal(str)
    stop_requested = Signal()
    mic_toggled = Signal(bool)
    minimize_requested = Signal()  # collapse to the orb
    typing_requested = (
        Signal()
    )  # the user clicked the text box: the shell lets it take keyboard focus (INV-7)
    state_changed = Signal(object)  # a BarState: the orb shows the same state
    moved = Signal()  # while the panel is dragged
    drag_finished = Signal()  # dropped: the shell saves the place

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
        self._styled_on_show = False
        self.setObjectName("commandBar")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # for the rounded corners only
        self.drag = DragMove(self)
        self.drag.on_step = self.moved.emit
        self._grip = _Grip()

        self._dot = _StatusDot()
        self.status = QLabel()
        self.status.setObjectName("barStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setFont(theme.font(self.status.font(), theme.META_PX, QFont.Weight.Medium))
        self.status.setAccessibleName(self._strings.label_for(BarState.IDLE))
        self.message = _MessageLabel()

        self.input = QLineEdit()
        self.input.setObjectName("barInput")
        self.input.setAccessibleName(self._strings.input_name)
        self.input.setPlaceholderText(self._strings.placeholder)
        self.input.setFont(theme.font(self.input.font(), theme.INPUT_PX))
        self.input.setFixedHeight(theme.BODY_HEIGHT + 2 * theme.RING_SPACE)
        # Wide enough for the whole placeholder in any language (padding, border, a little slack).
        side = theme.BODY_HEIGHT + 2 * theme.RING_SPACE
        self.input.setMinimumWidth(
            max(
                BAR_WIDTH - EDGE_LEFT - EDGE_RIGHT - side,
                self.input.fontMetrics().horizontalAdvance(self._strings.placeholder) + 48,
            )
        )
        self.input.returnPressed.connect(self._submit)
        self.input.textChanged.connect(self._sync_send)
        self.input.installEventFilter(self)  # the card's border shows that the field has focus

        # Icon-only circles; their words live in the accessible name and description.
        self.send = self._button("", "barSend", self._strings.send_name, theme.Kind.SOLID, theme.Icon.SEND)
        self.send.clicked.connect(self._submit)
        policy = self.send.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # appearing must not move anything
        self.send.setSizePolicy(policy)

        self.mic = self._button("", "barMic", self._strings.mic_name, theme.Kind.NEUTRAL, theme.Icon.MIC)
        self.mic.setAccessibleDescription(self._strings.mic)
        self.mic.setCheckable(True)
        self.mic.toggled.connect(self.mic_toggled)

        self.stop = self._button(
            self._strings.stop, "barStop", self._strings.stop, theme.Kind.OUTLINE, theme.Icon.STOP
        )
        self.stop.clicked.connect(self.stop_requested)

        self.minimize = self._button(
            "", "barMinimize", self._strings.minimize_name, theme.Kind.GHOST, theme.Icon.MINIMIZE
        )
        self.minimize.clicked.connect(self.minimize_requested)

        top = QHBoxLayout()
        top.setContentsMargins(EDGE_LEFT, 0, EDGE_RIGHT, 0)
        top.setSpacing(0)
        top.addWidget(self.input, 1)
        top.addWidget(self.minimize)

        # Status word and message, centred in a space that is always tall enough for the word and three lines.
        words = QVBoxLayout()
        words.setContentsMargins(TEXT_INSET, 0, 8, 0)
        words.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self._dot)
        head.addWidget(self.status)
        head.addStretch(1)
        words.addStretch(1)
        words.addLayout(head)
        words.addWidget(self.message)
        words.addStretch(1)
        self._words = QWidget()
        self._words.setLayout(words)
        self._words.setFixedHeight(self.status.sizeHint().height() + self.message.max_height())
        widest = max(
            QFontMetrics(self.status.font()).horizontalAdvance(label) for _s, label in self._strings.states
        )
        self._words.setMinimumWidth(TEXT_INSET + 12 + 6 + widest + 16)

        controls = QHBoxLayout()
        controls.setContentsMargins(EDGE_LEFT, 0, EDGE_RIGHT, 0)
        controls.setSpacing(2)  # each button already carries RING_SPACE around its body
        controls.addWidget(self._words, 1)
        for button in (self.send, self.mic, self.stop):
            controls.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.answer = AnswerView(self._strings.answer_name)
        self.copy = theme.PillButton(self._strings.copy, kind=theme.Kind.NEUTRAL)
        self.copy.setObjectName("barCopy")
        self.copy.setAccessibleName(self._strings.copy)
        self.copy.clicked.connect(self._copy_answer)
        metrics = QFontMetrics(self.copy.font())
        widest_copy = max(metrics.horizontalAdvance(w) for w in (self._strings.copy, self._strings.copied))
        self.copy.setMinimumWidth(widest_copy + 34 + 2 * theme.RING_SPACE)  # "Copied" must not move it
        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.setInterval(COPIED_MS)
        self._copied_timer.timeout.connect(self._reset_copy)

        below = QVBoxLayout()
        below.setContentsMargins(EDGE_LEFT, 0, EDGE_RIGHT, 6)
        below.setSpacing(6)
        below.addWidget(self.answer)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(self.copy)
        below.addLayout(foot)
        self._answer_box = QWidget()
        self._answer_box.setLayout(below)
        self._answer_box.setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 9)
        layout.setSpacing(0)
        layout.addWidget(self._grip)
        layout.addLayout(top)
        layout.addLayout(controls)
        layout.addWidget(self._answer_box)

        order: list[QWidget] = [self.input, self.send, self.mic, self.stop, self.minimize]
        for first, second in itertools.pairwise(order):
            QWidget.setTabOrder(first, second)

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
        """Show agent output on up to three lines, in reserved space; empty text clears it."""
        self.message.set_full_text(text)

    def set_answer(self, text: str) -> None:
        """Show all of what a finished task found out, as Markdown; a long answer scrolls. Empty text hides it
        again."""
        text = text.strip()
        self.answer.set_markdown(text)
        self._reset_copy()
        self._answer_box.setVisible(bool(text))
        if text:
            self._fit_answer()
        # Inner layout first: the window sizes itself from what the answer box says it needs now.
        for layout in (self._answer_box.layout(), self.layout()):
            if layout is not None:
                layout.invalidate()
                layout.activate()
        self.adjustSize()

    def _fit_answer(self) -> None:
        width = self.width() if self.isVisible() else max(self.minimumSizeHint().width(), BAR_WIDTH)
        inner = width - EDGE_LEFT - EDGE_RIGHT - 2 * TEXT_INSET
        cap = ANSWER_MAX_HEIGHT
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            cap = min(cap, max(140, screen.availableGeometry().height() // 2))
        height = self.answer.content_height(inner)
        if height > cap:
            height = self.answer.content_height(inner - 16)  # the scroll bar takes some of the width
        self.answer.setFixedHeight(min(height, cap) + 6)

    def _copy_answer(self) -> None:
        QGuiApplication.clipboard().setText(self.answer.source)
        self.copy.setText(self._strings.copied)
        self.copy.setAccessibleName(self._strings.copied)
        self._copied_timer.start()

    def _reset_copy(self) -> None:
        self._copied_timer.stop()
        self.copy.setText(self._strings.copy)
        self.copy.setAccessibleName(self._strings.copy)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            style.apply(self)  # the user switched light, dark or high contrast while we were open
            self.answer.render_markdown()
            if self._answer_box.isVisible():
                self._fit_answer()
            self.update()
        return super().event(event)

    def showEvent(self, event: QShowEvent) -> None:
        if not self._styled_on_show:
            self._styled_on_show = True
            style.refresh(self)
        super().showEvent(event)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.update()
        elif event.type() == QEvent.Type.MouseButtonPress and obj is self.input:
            self.typing_requested.emit()  # a click is how people expect to start typing
        return False

    def paintEvent(self, event: QPaintEvent) -> None:
        theme.paint_card(self, theme.BAR_RADIUS, focused=self.input.hasFocus())

    # ---- moving the panel -------------------------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # Only presses on the card itself get here: the field, buttons and answer take their own.
        if self.drag.press(event):
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.drag.move(event):
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.drag.release(event):
            self.drag_finished.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    @property
    def state(self) -> BarState:
        return self._state

    def set_state(self, state: BarState) -> None:
        if state is not self._state:
            self.message.release()
        self._state = state
        label = self._strings.label_for(state)
        self.status.setText(label)
        self.status.setAccessibleName(label)
        self.status.setAccessibleDescription(state.value)
        self._dot.set_state(state)
        self.state_changed.emit(state)
        # "Ready" is noise: at rest the space belongs to the hint, if there is one.
        self.status.setVisible(state is not BarState.IDLE)
        self._dot.setVisible(state is not BarState.IDLE)
        self.message.set_strong(state is BarState.ERROR)
        # The user may always type; only offline cannot accept a command.
        self.input.setEnabled(state is not BarState.OFFLINE)
        # Stop is never disabled. It does nothing harmful when idle, and it must work when it matters.
        self.stop.setEnabled(True)
        self.stop.set_kind(theme.Kind.SOLID if state in _BUSY else theme.Kind.OUTLINE)
        self._sync_send()

    def _sync_send(self) -> None:
        self.send.setVisible(
            bool(self.input.text().strip()) and self.input.isEnabled() and self._state not in _BUSY
        )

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
                if self._state not in _BUSY:
                    self.minimize_requested.emit()  # Esc folds the panel away to the orb; the draft stays
            event.accept()  # a draft is never cleared by Esc
            return
        super().keyPressEvent(event)


def _strings_for(scenario: object) -> BarStrings:
    t = scenario.t  # type: ignore[attr-defined]
    d = BarStrings()
    return replace(
        d,
        placeholder=t(d.placeholder),
        mic=t(d.mic),
        stop=t(d.stop),
        copy=t(d.copy),
        copied=t(d.copied),
        states=tuple((s, t(label)) for s, label in d.states),
    )


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix: every visible string goes through scenario.t()."""
    bar = CommandBar(_strings_for(scenario))
    bar.set_message(scenario.t("Clicking Save"))  # type: ignore[attr-defined]  # the message is checked too
    return bar


def build_error(scenario: object) -> QWidget:
    """Factory for the QA matrix: a failure that needs more than one line, with a draft ready to send."""
    bar = CommandBar(_strings_for(scenario))
    bar.set_state(BarState.ERROR)
    bar.set_message(
        scenario.t("I could not reach the planning service. Check your connection, then type continue.")  # type: ignore[attr-defined]
    )
    bar.input.setText(scenario.t("find the unpaid invoices"))  # type: ignore[attr-defined]
    return bar


def build_answer(scenario: object) -> QWidget:
    """Factory for the QA matrix: a finished task with a Markdown answer."""
    t = scenario.t  # type: ignore[attr-defined]
    bar = CommandBar(_strings_for(scenario))
    bar.set_state(BarState.DONE)
    bar.set_answer(
        f"**{t('Three invoices')}**\n\n- `INV-0412.pdf`\n- {t('due in April')}\n\n```\ndir *.pdf\n```"
    )
    return bar
