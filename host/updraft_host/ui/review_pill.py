"""The review pill: shown before a risky action (send, delete, purchase...) with a visible countdown.

Draft built to docs/ui/design-spec.md and INV-5: the action is never auto-confirmed. When the countdown
reaches zero the result is a cancellation, not a confirmation. Cancel has initial focus so that a stray
Enter cannot approve anything. The widget owns the countdown arithmetic (`tick`) but not a clock: the host
connects a 1 s timer to `tick`, which keeps the logic testable and keeps timing out of the paint path.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from updraft_host.ui import style, theme

MIN_TARGET = 32
CORNER_RADIUS = 24
MIN_WIDTH = 340
DEFAULT_SECONDS = 5
ARM_DELAY_S = 0.3  # Confirm ignores clicks for this long after the pill appears


@dataclass(frozen=True)
class PillStrings:
    title: str = "Review before it happens"
    confirm: str = "Confirm"
    cancel: str = "Cancel"
    countdown: str = "Cancels in {seconds} s"
    cancelled_by_timeout: str = "Cancelled: no answer"


class _CountdownRing(QWidget):
    """How much of the review time is left, as an arc. Decorative: the label next to it says it in words."""

    def __init__(self, total: int) -> None:
        super().__init__()
        self._total = max(1, total)
        self._remaining = total
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_remaining(self, remaining: int) -> None:
        self._remaining = remaining
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        t = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        circle = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        track = QColor(t.wait)
        track.setAlphaF(0.22)
        painter.setPen(QPen(track, 2.2))
        painter.drawEllipse(circle)
        arc = QPen(t.wait, 2.2)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(circle, 90 * 16, round(360 * 16 * self._remaining / self._total))
        painter.end()


class ReviewPill(QWidget):
    """Signals carry the id of the pending action so the engine can reject a confirm for the wrong one."""

    confirmed = Signal(str)  # action_id
    cancelled = Signal(str, str)  # action_id, reason: "user" | "timeout" | "blocked" | "paused"

    def __init__(
        self,
        action: str,
        strings: PillStrings | None = None,
        *,
        action_id: str = "",
        seconds: int = DEFAULT_SECONDS,
        arm_delay_s: float = ARM_DELAY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__()
        self._strings = strings or PillStrings()
        self._action_id = action_id
        self._remaining = seconds
        self._resolved = False
        self._clock = clock
        self._arm_delay_s = arm_delay_s
        self._shown_at = clock()
        self.setObjectName("reviewPill")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # for the rounded corners only

        self.title = QLabel(self._strings.title)
        self.title.setObjectName("pillTitle")
        self.title.setProperty("muted", True)
        self.title.setFont(theme.font(self.title.font(), 12, QFont.Weight.DemiBold))
        self.action = QLabel(action)
        self.action.setObjectName("pillAction")
        self.action.setTextFormat(Qt.TextFormat.PlainText)  # agent text is data; never render it as markup
        self.action.setFont(theme.font(self.action.font(), 16, QFont.Weight.DemiBold))
        self.action.setWordWrap(True)
        # Set here, not on the window: an explicit window minimum would stop long labels from widening it.
        self.action.setMinimumWidth(MIN_WIDTH - 40)
        self.countdown = QLabel()
        self.countdown.setObjectName("pillCountdown")
        self.countdown.setProperty("muted", True)
        self.countdown.setFont(theme.font(self.countdown.font(), 12))
        self._ring = _CountdownRing(seconds)

        self.confirm = theme.PillButton(self._strings.confirm, kind=theme.Kind.SOLID)
        self.confirm.setObjectName("pillConfirm")
        self.cancel = theme.PillButton(self._strings.cancel, kind=theme.Kind.NEUTRAL)
        self.cancel.setObjectName("pillCancel")
        self.cancel.setDefault(True)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.confirm.clicked.connect(self._confirm)
        self.cancel.clicked.connect(lambda: self._cancel("user"))

        timer_row = QHBoxLayout()
        timer_row.setSpacing(8)
        timer_row.addWidget(self._ring)
        timer_row.addWidget(self.countdown, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(2)  # each button already carries theme.RING_SPACE around its body
        buttons.addWidget(self.cancel, 1)
        buttons.addWidget(self.confirm, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 15)
        layout.setSpacing(0)
        layout.addWidget(self.title)
        layout.addSpacing(6)
        layout.addWidget(self.action)
        layout.addSpacing(10)
        layout.addLayout(timer_row)
        layout.addSpacing(13)
        buttons.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(buttons)

        style.apply(self)
        self.setAccessibleName(self._strings.title)
        self.setAccessibleDescription(action)
        self._refresh()

    @property
    def remaining(self) -> int:
        return self._remaining

    @property
    def resolved(self) -> bool:
        return self._resolved

    def tick(self) -> None:
        """One second has passed. Reaching zero cancels; it never confirms."""
        if self._resolved:
            return
        self._remaining = max(0, self._remaining - 1)
        self._refresh()
        if self._remaining == 0:
            self._cancel("timeout")

    def _refresh(self) -> None:
        text = self._strings.countdown.format(seconds=self._remaining)
        self.countdown.setText(text)
        self.countdown.setAccessibleName(text)
        self._ring.set_remaining(self._remaining)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            style.apply(self)  # the user switched light, dark or high contrast while we were open
            self.update()
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        theme.paint_card(self, CORNER_RADIUS)

    def showEvent(self, event: QShowEvent) -> None:
        self._shown_at = self._clock()  # the stray-click guard counts from when the user can actually see it
        super().showEvent(event)

    @property
    def armed(self) -> bool:
        return self._clock() - self._shown_at >= self._arm_delay_s

    def _confirm(self) -> None:
        # A click already in flight when the pill appeared must not land on Confirm.
        if not self._resolved and self.armed:
            self._resolved = True
            self.confirmed.emit(self._action_id)

    def dismiss(self, reason: str) -> None:
        """Resolve as cancelled for a reason other than the user or the timer (the window was blocked, the
        session was paused). Never confirms."""
        self._cancel(reason)

    def _cancel(self, reason: str) -> None:
        if not self._resolved:
            self._resolved = True
            if reason == "timeout":
                self.countdown.setText(self._strings.cancelled_by_timeout)
            self.cancelled.emit(self._action_id, reason)


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix."""
    t = scenario.t  # type: ignore[attr-defined]
    d = PillStrings()
    strings = PillStrings(
        title=t(d.title),
        confirm=t(d.confirm),
        cancel=t(d.cancel),
        countdown=t(d.countdown),
        cancelled_by_timeout=t(d.cancelled_by_timeout),
    )
    return ReviewPill(t("Send the email to Priya"), strings, action_id="demo-1")
