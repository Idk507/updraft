"""The command bar: the small floating panel where the user types or speaks to Updraft.

Draft built to docs/ui/design-spec.md. It owns presentation and input only; it never talks to the engine or
to Windows. Placement (top centre, snap to corners, hover X) and window flags are applied by the host shell.

Rules enforced here:
- Stop is always visible and enabled, in every state (INV-3).
- A single Esc never clears what the user typed; Esc twice within one second asks to stop (INV-3).
- Every control has an accessible name and a Tab stop; colour comes from the palette only.

The Esc handling here is only a fallback for when the bar happens to have keyboard focus, which it normally
does not. The real hard stop is the guard process's global hook (INV-3); this widget does not replace it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from updraft_host.ui import style

DOUBLE_ESC_SECONDS = 1.0
MIN_TARGET = 32
MINIMIZE_GLYPH = chr(
    0x2212
)  # MINUS SIGN; centred, unlike an underscore (written as chr() to keep lint happy)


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

        self.status = QLabel()
        self.status.setObjectName("barStatus")
        self.status.setAccessibleName(self._strings.label_for(BarState.IDLE))

        self.input = QLineEdit()
        self.input.setObjectName("barInput")
        self.input.setAccessibleName(self._strings.input_name)
        self.input.setPlaceholderText(self._strings.placeholder)
        self.input.setMinimumHeight(MIN_TARGET)
        # Wide enough for the whole placeholder in any language (padding 8+8, border 2, a little slack).
        self.input.setMinimumWidth(
            max(180, self.input.fontMetrics().horizontalAdvance(self._strings.placeholder) + 32)
        )
        self.input.returnPressed.connect(self._submit)

        self.mic = self._button(self._strings.mic, "barMic", self._strings.mic_name)
        self.mic.setCheckable(True)
        self.mic.toggled.connect(self.mic_toggled)

        self.stop = self._button(self._strings.stop, "barStop", self._strings.stop)
        self.stop.clicked.connect(self.stop_requested)

        self.minimize = self._button(MINIMIZE_GLYPH, "barMinimize", self._strings.minimize_name)
        self.minimize.setMinimumWidth(MIN_TARGET)
        glyph_font = self.minimize.font()
        glyph_font.setBold(True)  # a one-pixel underscore never reaches full contrast at 125 percent scale
        glyph_font.setPointSize(glyph_font.pointSize() + 4)  # so make the stroke at least two device pixels
        self.minimize.setFont(glyph_font)
        self.minimize.clicked.connect(self.minimize_requested)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        for widget in (self.status, self.input, self.mic, self.stop, self.minimize):
            layout.addWidget(widget)
        layout.setStretchFactor(self.input, 1)
        style.apply(self)
        self.set_state(BarState.IDLE)

    @staticmethod
    def _button(text: str, object_name: str, accessible_name: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(object_name)
        button.setAccessibleName(accessible_name)
        button.setMinimumHeight(MIN_TARGET)
        return button

    @property
    def state(self) -> BarState:
        return self._state

    def set_state(self, state: BarState) -> None:
        self._state = state
        label = self._strings.label_for(state)
        self.status.setText(label)
        self.status.setAccessibleName(label)
        self.status.setAccessibleDescription(state.value)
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
    return CommandBar(strings)
