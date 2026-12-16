"""Colour tokens and the shared painted pieces of Updraft's floating chrome (command bar, review pill).

This is the only place in the UI that knows colour values. `tokens_for` picks the light or the dark set
from the lightness of the palette's window colour. In a high-contrast theme every token is a palette role
instead, so the user's own system colours win.
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import QPushButton, QWidget


@dataclass(frozen=True)
class Tokens:
    surface: QColor  # the card itself; always fully opaque
    border: QColor  # hairline around the card
    text: QColor
    muted: QColor  # secondary text and placeholder; still 4.5:1 on the surface
    field: QColor  # fill of the text input
    control: QColor  # fill of a neutral button
    control_hover: QColor
    control_border: QColor
    solid: QColor  # fill of Stop, Confirm and a checked toggle
    solid_hover: QColor
    solid_text: QColor
    ring: QColor  # keyboard focus ring
    ok: QColor  # status dot hues; the dot's shape and the status word carry the meaning too
    busy: QColor
    wait: QColor
    bad: QColor


DARK = Tokens(
    surface=QColor("#181818"),
    border=QColor("#353535"),
    text=QColor("#ededed"),
    muted=QColor("#a6a6a6"),
    field=QColor("#242424"),
    control=QColor("#2b2b2b"),
    control_hover=QColor("#383838"),
    control_border=QColor("#3b3b3b"),
    solid=QColor("#f4f4f4"),
    solid_hover=QColor("#d9d9d9"),
    solid_text=QColor("#0d0d0d"),
    ring=QColor("#6ea8fe"),
    ok=QColor("#3ecf8e"),
    busy=QColor("#6ea8fe"),
    wait=QColor("#f0b44c"),
    bad=QColor("#ff6b6b"),
)

LIGHT = Tokens(
    surface=QColor("#ffffff"),
    border=QColor("#dedede"),
    text=QColor("#0d0d0d"),
    muted=QColor("#5d5d5d"),
    field=QColor("#f3f3f3"),
    control=QColor("#f1f1f1"),
    control_hover=QColor("#e4e4e4"),
    control_border=QColor("#e2e2e2"),
    solid=QColor("#0d0d0d"),
    solid_hover=QColor("#363636"),
    solid_text=QColor("#ffffff"),
    ring=QColor("#2563eb"),
    ok=QColor("#12805c"),
    busy=QColor("#2563eb"),
    wait=QColor("#9a6200"),
    bad=QColor("#c62828"),
)


def _from_palette(palette: QPalette) -> Tokens:
    role = QPalette.ColorRole
    window = palette.color(role.Window)
    text = palette.color(role.WindowText)
    accent = palette.color(role.Highlight)
    return Tokens(
        surface=window,
        border=text,
        text=text,
        muted=text,
        field=palette.color(role.Base),
        control=palette.color(role.Button),
        control_hover=palette.color(role.Button),
        control_border=palette.color(role.ButtonText),
        solid=accent,
        solid_hover=accent,
        solid_text=palette.color(role.HighlightedText),
        ring=accent,
        ok=text,
        busy=text,
        wait=text,
        bad=text,
    )


def system_high_contrast() -> bool:
    """Whether the operating system says a high-contrast theme is on."""
    hints = QGuiApplication.styleHints()
    accessibility = getattr(hints, "accessibility", None)  # Qt 6.10+
    if (
        accessibility is not None
        and accessibility().contrastPreference() == Qt.ContrastPreference.HighContrast
    ):
        return True
    if sys.platform == "win32":

        class HighContrast(ctypes.Structure):
            _fields_ = (("size", ctypes.c_uint), ("flags", ctypes.c_uint32), ("scheme", ctypes.c_void_p))

        info = HighContrast()
        info.size = ctypes.sizeof(info)
        # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-systemparametersinfow
        spi_get_high_contrast, hcf_on = 0x0042, 0x1
        user32 = ctypes.WinDLL("user32")
        if user32.SystemParametersInfoW(spi_get_high_contrast, info.size, ctypes.byref(info), 0):
            return bool(info.flags & hcf_on)
    return False


def looks_high_contrast(palette: QPalette) -> bool:
    """A palette whose surfaces are all one colour with extreme text contrast is a high-contrast scheme."""
    role = QPalette.ColorRole
    window = palette.color(role.Window)
    flat = window == palette.color(role.Base) == palette.color(role.Button)
    return flat and abs(window.lightness() - palette.color(role.WindowText).lightness()) >= 230


_cache: tuple[int, Tokens] | None = None


def tokens_for(palette: QPalette) -> Tokens:
    if system_high_contrast() or looks_high_contrast(palette):
        return _from_palette(palette)
    return DARK if palette.color(QPalette.ColorRole.Window).lightness() < 128 else LIGHT


def current() -> Tokens:
    """Tokens for the application palette, cached until the palette changes (this is read while painting)."""
    global _cache
    palette = QGuiApplication.palette()
    key = palette.cacheKey()
    if _cache is None or _cache[0] != key:
        _cache = (key, tokens_for(palette))
    return _cache[1]


def font(base: QFont, pixels: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    out = QFont(base)
    out.setFamilies(["Segoe UI Variable Text", "Segoe UI", *base.families()])
    out.setPixelSize(pixels)
    out.setWeight(weight)
    return out


def paint_card(widget: QWidget, radius: float) -> None:
    """The opaque rounded surface with a hairline border. It fills the widget: no shadow, no extra margin."""
    t = current()
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(t.border, 1.0))
    painter.setBrush(t.surface)
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    r = min(radius, rect.height() / 2)
    painter.drawRoundedRect(rect, r, r)
    painter.end()


class Kind(Enum):
    SOLID = "solid"
    NEUTRAL = "neutral"
    GHOST = "ghost"


class Icon(Enum):
    NONE = "none"
    STOP = "stop"
    MIC = "mic"
    MINIMIZE = "minimize"


RING_SPACE = 3  # logical px reserved around the body for the focus ring and the gap inside it
BODY_HEIGHT = 32


class PillButton(QPushButton):
    """A fully rounded button that paints itself from the tokens, with an offset keyboard focus ring.

    With text it is a pill (optionally with a leading icon); with an icon only it is a circle.
    """

    def __init__(self, text: str = "", *, kind: Kind = Kind.NEUTRAL, icon: Icon = Icon.NONE) -> None:
        super().__init__(text)
        self._kind = kind
        self._icon_kind = icon
        self.setFont(font(self.font(), 13, QFont.Weight.DemiBold))
        self.setMinimumHeight(BODY_HEIGHT + 2 * RING_SPACE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _icon_width(self) -> int:
        if self._icon_kind is Icon.NONE:
            return 0
        return 10 if self._icon_kind is Icon.STOP else 18

    def sizeHint(self) -> QSize:
        height = BODY_HEIGHT + 2 * RING_SPACE
        if not self.text():
            return QSize(height, height)
        gap = 8 if self._icon_width() else 0
        width = self.fontMetrics().horizontalAdvance(self.text()) + self._icon_width() + gap + 34
        return QSize(max(width + 2 * RING_SPACE, height), height)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        t = current()
        hovered = self.underMouse() and self.isEnabled()
        filled = self._kind is Kind.SOLID or self.isChecked()
        border: QColor | None = None
        if filled:
            fill = t.solid_hover if hovered or self.isDown() else t.solid
            ink = t.solid_text
        elif self._kind is Kind.GHOST:
            fill = t.control_hover if hovered or self.isDown() else t.control
            ink = t.text
            border = t.control_border
        else:
            fill = t.control_hover if hovered or self.isDown() else t.control
            ink = t.text
            border = t.control_border
        if not self.isEnabled():
            ink = t.muted

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect())
        body = outer.adjusted(RING_SPACE, RING_SPACE, -RING_SPACE, -RING_SPACE)
        radius = body.height() / 2
        painter.setPen(QPen(border, 1.0) if border is not None else Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(
            body if border is None else body.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius
        )

        if self.hasFocus():
            ring = outer.adjusted(1, 1, -1, -1)
            painter.setPen(QPen(t.ring, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(ring, ring.height() / 2, ring.height() / 2)

        text = self.text()
        icon_w = self._icon_width()
        gap = 8 if icon_w and text else 0
        text_w = self.fontMetrics().horizontalAdvance(text) if text else 0
        content_w = icon_w + gap + text_w
        left = body.center().x() - content_w / 2
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        icon_x = left + (text_w + gap if rtl else 0)
        text_x = left + (0 if rtl else icon_w + gap)
        if icon_w:
            self._paint_icon(painter, QPointF(icon_x + icon_w / 2, body.center().y()), ink)
        if text:
            painter.setPen(ink)
            painter.setFont(self.font())
            painter.drawText(
                QRectF(text_x - 2, body.top(), text_w + 4, body.height()),
                Qt.AlignmentFlag.AlignCenter,
                text,
            )
        painter.end()

    def _paint_icon(self, painter: QPainter, c: QPointF, ink: QColor) -> None:
        painter.save()
        painter.translate(c)
        if self._icon_kind is Icon.STOP:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawRoundedRect(QRectF(-5, -5, 10, 10), 2.5, 2.5)
        else:
            pen = QPen(ink, 1.7)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._icon_kind is Icon.MIC:
                painter.drawRoundedRect(QRectF(-3, -8, 6, 11), 3, 3)
                painter.drawArc(QRectF(-6, -6.5, 12, 12), 180 * 16, 180 * 16)
                painter.drawLine(QPointF(0, 5.5), QPointF(0, 8))
            elif self._icon_kind is Icon.MINIMIZE:
                painter.drawLine(QPointF(-5.5, 0), QPointF(5.5, 0))
        painter.restore()
