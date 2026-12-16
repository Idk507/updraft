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

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from updraft_host.ui import style

MIN_TARGET = 32
DEFAULT_SECONDS = 5
ARM_DELAY_S = 0.3  # Confirm ignores clicks for this long after the pill appears


@dataclass(frozen=True)
class PillStrings:
    title: str = "Review before it happens"
    confirm: str = "Confirm"
    cancel: str = "Cancel"
    countdown: str = "Cancels in {seconds} s"
    cancelled_by_timeout: str = "Cancelled: no answer"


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

        self.title = QLabel(self._strings.title)
        self.title.setObjectName("pillTitle")
        self.action = QLabel(action)
        self.action.setObjectName("pillAction")
        self.action.setWordWrap(True)
        self.countdown = QLabel()
        self.countdown.setObjectName("pillCountdown")

        self.confirm = QPushButton(self._strings.confirm)
        self.confirm.setObjectName("pillConfirm")
        self.cancel = QPushButton(self._strings.cancel)
        self.cancel.setObjectName("pillCancel")
        for button in (self.confirm, self.cancel):
            button.setMinimumHeight(MIN_TARGET)
        self.cancel.setDefault(True)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.confirm.clicked.connect(self._confirm)
        self.cancel.clicked.connect(lambda: self._cancel("user"))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.confirm)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        for widget in (self.title, self.action, self.countdown):
            layout.addWidget(widget)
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
