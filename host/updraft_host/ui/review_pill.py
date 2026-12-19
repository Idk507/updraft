"""The review card: shown before a risky action (send, delete, purchase...) with a visible countdown.

Built to docs/ui/design-spec.md and INV-5: the action is never auto-confirmed. When the countdown
reaches zero the result is a cancellation, not a confirmation. Cancel has initial focus so that a stray
Enter cannot approve anything. The widget owns the countdown arithmetic (`tick`) but not a clock: the host
connects a 1 s timer to `tick`, which keeps the logic testable and keeps timing out of the paint path.

The host hands over what will happen (`rules.describe`) and, separately, why it is asking. The first is split
for display only (`split_summary`): a lead line and the command in a monospace block. Every character of the
command is in the block, as plain text, with invisible characters spelled out. Text that does not fit scrolls,
and Confirm stays off until it has been scrolled to the end.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QShowEvent,
    QTextDocument,
    QTextOption,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QTextEdit, QVBoxLayout, QWidget

from updraft_host.ui import style, theme

MIN_TARGET = 32
CARD_WIDTH = 520
PADDING = 20
DEFAULT_SECONDS = 5
ARM_DELAY_S = 0.3  # Confirm ignores clicks for this long after the pill appears

_LEADS = {
    "Run in the terminal:": "shell",
    "Open this page in Chrome:": "page",
    "Search the web in Chrome for:": "search",
}
_WRITE_LEAD = re.compile(r"Write the file .* \(\d+ characters\):")
# Chooses the colour of the confirm button, nothing else. It is not a safety check: the rules already ran.
_DESTRUCTIVE = re.compile(
    r"(?<![\w-])(remove-item|rm|ri|del|erase|rmdir|rd|clear-content|clear-recyclebin|format-volume|format|"
    r"delete|uninstall|discard|trash)(?![\w-])|would be overwritten",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Summary:
    """The host's summary cut into what the card draws. ``lead`` and ``body`` are contiguous slices of it;
    only the line break after the lead is not drawn."""

    kind: str  # "shell" | "write" | "page" | "search" | "other"
    lead: str
    body: str


def split_summary(summary: str) -> Summary:
    """For display only. The reason is never looked for in here: it arrives as its own argument."""
    first, newline, rest = summary.partition("\n")
    if newline and rest:
        if first in _LEADS:
            return Summary(_LEADS[first], first, rest)
        if _WRITE_LEAD.fullmatch(first):  # this line holds a path, so it belongs in the block with the rest
            return Summary("write", "", summary)
    return Summary("other", "", summary)


def _visible(text: str) -> str:
    """``text`` as it is drawn: direction overrides, zero-width marks and control characters are written out,
    because drawn as themselves they can reverse or hide part of a command (INV-5)."""
    return "".join(
        f"\\u{{{ord(c):04X}}}"
        if c not in "\n\t" and unicodedata.category(c) in {"Cf", "Cc", "Zl", "Zp"}
        else c
        for c in text
    )


@dataclass(frozen=True)
class PillStrings:
    title: str = "Review before it happens"
    confirm: str = "Confirm"
    cancel: str = "Cancel"
    countdown: str = "Cancels in {seconds} s"
    cancelled_by_timeout: str = "Cancelled: no answer"
    shell_title: str = "Run this command?"
    shell_confirm: str = "Run"
    write_title: str = "Write this file?"
    write_confirm: str = "Write"
    page_title: str = "Open this page?"
    page_confirm: str = "Open"
    search_title: str = "Search the web for this?"
    search_confirm: str = "Search"
    more_lines: str = "More lines below: {count}. Scroll to read all of it."
    end_reached: str = "That is all of it."
    text_name: str = "What will happen"
    reason_name: str = "Why Updraft is asking"

    def for_kind(self, kind: str) -> tuple[str, str]:
        return {
            "shell": (self.shell_title, self.shell_confirm),
            "write": (self.write_title, self.write_confirm),
            "page": (self.page_title, self.page_confirm),
            "search": (self.search_title, self.search_confirm),
        }.get(kind, (self.title, self.confirm))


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
        painter.setPen(QPen(track, 2.0))
        painter.drawEllipse(circle)
        arc = QPen(t.wait, 2.0)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(circle, 90 * 16, round(360 * 16 * self._remaining / self._total))
        painter.end()


class _TextBlock(QTextEdit):
    """Read-only plain text that breaks anywhere and scrolls when it is taller than ``max_lines``.

    A label cannot do this: it will not break a long path, and it cannot scroll. ``text()`` returns exactly
    what was put in (``toPlainText`` would turn non-breaking spaces into ordinary ones)."""

    def __init__(
        self, text: str, object_name: str, accessible_name: str, font: QFont, width: int, max_lines: int
    ) -> None:
        super().__init__()
        self._text = text
        self._drawn = _visible(text)
        self._margin = 2 if object_name == "pillAction" else 0
        self.setObjectName(object_name)
        self.setAccessibleName(accessible_name)
        self.setAccessibleDescription(self._drawn)
        self.setFont(font)
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setAcceptDrops(False)
        self.setUndoRedoEnabled(False)
        self.setTabChangesFocus(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)  # a menu would be a new window (INV-11)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document = self.document()
        document.setDocumentMargin(self._margin)
        option = document.defaultTextOption()
        option.setTextDirection(Qt.LayoutDirection.LeftToRight)  # a command reads the same in every locale
        document.setDefaultTextOption(option)
        self.setPlainText(self._drawn)
        self._width = width
        self._max_lines = max_lines
        self.setFixedWidth(width)

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:
        return QSize(self._width, self.maximumHeight())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()  # the size `fit` chose; Qt's default asks for 80 px whatever the text is

    def textFormat(self) -> Qt.TextFormat:
        return Qt.TextFormat.PlainText

    def fit(self) -> None:
        """Set the height from the content. Needs the stylesheet, so the card calls it after applying one."""
        self.ensurePolished()
        chrome = self.height() - self.viewport().height()
        side = self.width() - self.viewport().width()
        if not self.isVisible():
            padding = 8 if self.objectName() == "pillAction" else 0
            chrome = side = 2 * (2 + padding)
        probe = QTextDocument()
        probe.setDefaultFont(self.font())
        probe.setDocumentMargin(self._margin)
        probe.setDefaultTextOption(self.document().defaultTextOption())
        option = probe.defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        probe.setDefaultTextOption(option)
        probe.setPlainText(self._drawn)
        probe.setTextWidth(self._width - side)
        content = math.ceil(probe.size().height())
        cap = self._max_lines * self.fontMetrics().lineSpacing() + 4
        if content > cap:
            probe.setTextWidth(self._width - side - 10)  # the scroll bar takes some of the width
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        else:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(min(content, cap) + chrome)

    @property
    def overflows(self) -> bool:
        return self.verticalScrollBarPolicy() is Qt.ScrollBarPolicy.ScrollBarAlwaysOn

    @property
    def at_end(self) -> bool:
        if not self.overflows:
            return True
        # Before the first layout the scroll range is still zero, and nothing has been read yet.
        return self.verticalScrollBar().maximum() > 0 and self.lines_below() == 0

    def lines_below(self) -> int:
        bar = self.verticalScrollBar()
        return math.ceil(max(0, bar.maximum() - bar.value()) / max(1, self.fontMetrics().lineSpacing()))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # A press inside a selection would start a drag, which is another top-level window. Select afresh.
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        super().mousePressEvent(event)


def _reserve_height(label: QLabel, width: int, *texts: str) -> None:
    """Fix ``label``'s height to what the tallest of ``texts`` (or its own text) needs at ``width``."""
    bounds = [
        label.fontMetrics().boundingRect(0, 0, width, 100_000, int(Qt.TextFlag.TextWordWrap), text).height()
        for text in texts or (label.text(),)
    ]
    label.setFixedHeight(max(bounds) + 2)


def _command_lines_that_fit() -> int:
    """How many lines of command the card may show before it scrolls: as many as leave room on this screen for
    the bar above and the buttons below."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return 12
    return max(6, min(18, (screen.availableGeometry().height() - 430) // 18))


class ReviewPill(QWidget):
    """Signals carry the id of the pending action so the engine can reject a confirm for the wrong one."""

    confirmed = Signal(str)  # action_id
    cancelled = Signal(str, str)  # action_id, reason: "user" | "timeout" | "blocked" | "paused"

    def __init__(
        self,
        action: str,
        strings: PillStrings | None = None,
        *,
        reason: str = "",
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
        self._styled_on_show = False
        self._read: set[_TextBlock] = set()  # blocks that have been shown to their end
        self._clock = clock
        self._arm_delay_s = arm_delay_s
        self._shown_at = clock()
        self.setObjectName("reviewPill")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # for the rounded corners only

        parts = split_summary(action)
        heading, verb = self._strings.for_kind(parts.kind)
        inner = CARD_WIDTH - 2 * PADDING

        self.title = QLabel(heading)
        self.title.setObjectName("pillTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setFont(theme.font(self.title.font(), theme.TITLE_PX, QFont.Weight.DemiBold))
        self.title.setWordWrap(True)
        # Set here, not on the window: an explicit window minimum would stop long labels from widening it.
        self.title.setMinimumWidth(inner)

        self.lead = QLabel(
            parts.lead
        )  # one of a few fixed host phrases; anything with a path is in the block
        self.lead.setObjectName("pillLead")
        self.lead.setTextFormat(Qt.TextFormat.PlainText)
        self.lead.setProperty("muted", True)
        self.lead.setFont(theme.font(self.lead.font(), theme.META_PX))
        self.lead.setWordWrap(True)
        self.lead.setVisible(bool(parts.lead))
        self.action = _TextBlock(
            parts.body,
            "pillAction",
            self._strings.text_name,
            theme.mono(self.font()),
            inner,
            max_lines=_command_lines_that_fit(),
        )
        self.more = QLabel()
        self.more.setObjectName("pillMore")
        self.more.setTextFormat(Qt.TextFormat.PlainText)
        self.more.setFont(theme.tabular(theme.font(self.more.font(), theme.SMALL_PX)))
        self.more.setWordWrap(True)
        self.more.setVisible(False)
        self.reason = _TextBlock(
            reason,
            "pillReason",
            self._strings.reason_name,
            theme.font(self.font(), theme.META_PX),
            inner,
            max_lines=4,
        )
        self.reason.setVisible(bool(reason))

        self.countdown = QLabel()
        self.countdown.setObjectName("pillCountdown")
        self.countdown.setProperty("muted", True)
        self.countdown.setFont(theme.tabular(theme.font(self.countdown.font(), theme.SMALL_PX)))
        self.countdown.setWordWrap(True)
        self._ring = _CountdownRing(seconds)

        kind = theme.Kind.DANGER if _DESTRUCTIVE.search(f"{action}\n{reason}") else theme.Kind.SOLID
        self.confirm = theme.PillButton(verb, kind=kind)
        self.confirm.setObjectName("pillConfirm")
        self.cancel = theme.PillButton(self._strings.cancel, kind=theme.Kind.NEUTRAL)
        self.cancel.setObjectName("pillCancel")
        self.cancel.setDefault(True)
        self.confirm.clicked.connect(self._confirm)
        self.cancel.clicked.connect(lambda: self._cancel("user"))
        for button in (self.cancel, self.confirm):
            # An explicit minimum replaces the hint, so it must never be less than the label needs.
            button.setMinimumWidth(max(96, button.sizeHint().width()))

        # The two buttons together on the right, Cancel then the verb. The countdown shares their row when it
        # fits there on one line and takes a row of its own when it does not.
        timer_row = QHBoxLayout()
        timer_row.setSpacing(6)
        timer_row.addWidget(self._ring)
        timer_row.addWidget(self.countdown, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(2)  # each button already carries theme.RING_SPACE around its body
        metrics = self.countdown.fontMetrics()
        words = max(
            metrics.horizontalAdvance(self._strings.countdown.format(seconds=max(seconds, 88))),
            metrics.horizontalAdvance(self._strings.cancelled_by_timeout),
        )
        buttons_width = self.cancel.minimumWidth() + self.confirm.minimumWidth() + 2
        inline = 22 + words + 12 + buttons_width <= inner
        if inline:
            bottom.addLayout(timer_row, 1)
            bottom.addSpacing(10)
        else:
            self.countdown.setFixedWidth(inner - 22)
            _reserve_height(self.countdown, inner - 22)
            timer_row.addStretch(1)
            bottom.addStretch(1)
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.confirm)

        # A top-level window does not grow for a label that wraps, so wrapped text would be drawn over the
        # command. Every label that can wrap is given its height up front.
        _reserve_height(self.title, inner)
        _reserve_height(self.lead, inner)
        _reserve_height(
            self.more, inner, self._strings.more_lines.format(count=8888), self._strings.end_reached
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(PADDING, PADDING - 2, PADDING, PADDING - theme.RING_SPACE)
        layout.setSpacing(0)
        layout.addWidget(self.title)
        layout.addSpacing(12 if not parts.lead else 6)
        layout.addWidget(self.lead)
        if parts.lead:
            layout.addSpacing(8)
        layout.addWidget(self.action)
        layout.addWidget(self.more)
        layout.addSpacing(8)
        layout.addWidget(self.reason)
        layout.addSpacing(12)
        if not inline:
            layout.addLayout(timer_row)
            layout.addSpacing(8)
        layout.addLayout(bottom)

        QWidget.setTabOrder(self.cancel, self.confirm)
        QWidget.setTabOrder(self.confirm, self.action)
        QWidget.setTabOrder(self.action, self.reason)
        self.cancel.setFocus(
            Qt.FocusReason.OtherFocusReason
        )  # after the layout owns it, or it does not stick

        style.apply(self)
        for block in (self.action, self.reason):
            block.fit()
        for block in (self.action, self.reason):
            bar = block.verticalScrollBar()
            bar.valueChanged.connect(self._update_more)
            bar.rangeChanged.connect(self._update_more)
        self._update_more()
        self.setAccessibleName(heading)
        self.setAccessibleDescription(_visible(f"{action}\n\n{reason}" if reason else action))
        self._refresh()

    @property
    def read_in_full(self) -> bool:
        return all(block in self._read or not block.overflows for block in (self.action, self.reason))

    def _update_more(self) -> None:
        for block in (self.action, self.reason):
            if block.at_end:
                self._read.add(block)
        self.confirm.setEnabled(self.read_in_full)
        if not self.action.overflows:
            self.more.setVisible(False)
            return
        below = self.action.lines_below()
        self.more.setText(
            self._strings.end_reached
            if self.action.at_end
            else self._strings.more_lines.format(count=max(1, below))
        )
        self.more.setVisible(True)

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
        theme.paint_card(self, theme.CARD_RADIUS)

    def showEvent(self, event: QShowEvent) -> None:
        self._shown_at = self._clock()  # the stray-click guard counts from when the user can actually see it
        if not self._styled_on_show:
            self._styled_on_show = True
            style.refresh(self)
        super().showEvent(event)
        self._update_more()

    @property
    def armed(self) -> bool:
        return self._clock() - self._shown_at >= self._arm_delay_s

    def _confirm(self) -> None:
        # A click already in flight when the pill appeared must not land on Confirm.
        if not self._resolved and self.armed and self.read_in_full:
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


def _strings_for(scenario: object) -> PillStrings:
    t = scenario.t  # type: ignore[attr-defined]
    d = PillStrings()
    return replace(
        d,
        title=t(d.title),
        confirm=t(d.confirm),
        cancel=t(d.cancel),
        countdown=t(d.countdown),
        cancelled_by_timeout=t(d.cancelled_by_timeout),
        shell_title=t(d.shell_title),
        shell_confirm=t(d.shell_confirm),
        more_lines=t(d.more_lines),
    )


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix."""
    t = scenario.t  # type: ignore[attr-defined]
    return ReviewPill(t("Send the email to Priya"), _strings_for(scenario), action_id="demo-1")


def build_command(scenario: object) -> QWidget:
    """Factory for the QA matrix: a long destructive command with a reason, tall enough to scroll."""
    lines = [f"Copy-Item -Path .\\reports\\2026-{i:02}.csv -Destination D:\\backup" for i in range(1, 22)]
    body = "\n".join(["Remove-Item -Path .\\build -Recurse -Force", *lines])
    return ReviewPill(
        "Run in the terminal:\n" + body,
        _strings_for(scenario),
        reason="Why I am asking: a terminal command that may change something.",
        action_id="demo-2",
        seconds=30,
    )
