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
    field: QColor  # fill of code blocks and other inset areas
    control: QColor  # fill of a neutral button
    control_hover: QColor
    control_border: QColor
    outline: QColor  # border of a quiet outlined button (Stop while nothing is running)
    solid: QColor  # fill of the primary button and a checked toggle
    solid_hover: QColor
    solid_text: QColor
    danger: QColor  # fill of a destructive confirm
    danger_hover: QColor
    danger_text: QColor
    scrollbar: QColor
    ring: QColor  # keyboard focus ring
    ok: QColor  # status dot hues; the dot's shape and the status word carry the meaning too
    busy: QColor
    wait: QColor
    bad: QColor
    shadow_alpha: float  # strength of the painted bottom edge of a card; 0 in high contrast


DARK = Tokens(
    surface=QColor("#212121"),
    border=QColor("#383838"),
    text=QColor("#ececec"),
    muted=QColor("#ababab"),
    field=QColor("#2f2f2f"),
    control=QColor("#2f2f2f"),
    control_hover=QColor("#3a3a3a"),
    control_border=QColor("#2f2f2f"),
    outline=QColor("#454545"),
    solid=QColor("#ececec"),
    solid_hover=QColor("#ffffff"),
    solid_text=QColor("#0d0d0d"),
    danger=QColor("#ff7a70"),
    danger_hover=QColor("#ff968e"),
    danger_text=QColor("#0d0d0d"),
    scrollbar=QColor("#767676"),
    ring=QColor("#7ab0ff"),
    ok=QColor("#3ecf8e"),
    busy=QColor("#7ab0ff"),
    wait=QColor("#f0b44c"),
    bad=QColor("#ff7a70"),
    shadow_alpha=0.34,
)

LIGHT = Tokens(
    surface=QColor("#ffffff"),
    border=QColor("#e1e1e1"),
    text=QColor("#0d0d0d"),
    muted=QColor("#5d5d5d"),
    field=QColor("#f4f4f4"),
    control=QColor("#f4f4f4"),
    control_hover=QColor("#eaeaea"),
    control_border=QColor("#f4f4f4"),
    outline=QColor("#dcdcdc"),
    solid=QColor("#0d0d0d"),
    solid_hover=QColor("#2e2e2e"),
    solid_text=QColor("#ffffff"),
    danger=QColor("#b42318"),
    danger_hover=QColor("#912018"),
    danger_text=QColor("#ffffff"),
    scrollbar=QColor("#8a8a8a"),
    ring=QColor("#2563eb"),
    ok=QColor("#0f7a55"),
    busy=QColor("#2563eb"),
    wait=QColor("#8a5a00"),
    bad=QColor("#b42318"),
    shadow_alpha=0.09,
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
        outline=palette.color(role.ButtonText),
        solid=accent,
        solid_hover=accent,
        solid_text=palette.color(role.HighlightedText),
        danger=accent,
        danger_hover=accent,
        danger_text=palette.color(role.HighlightedText),
        scrollbar=text,
        ring=accent,
        ok=text,
        busy=text,
        wait=text,
        bad=text,
        shadow_alpha=0.0,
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


_cache: tuple[tuple[int, ...], Tokens] | None = None


def tokens_for(palette: QPalette) -> Tokens:
    if system_high_contrast() or looks_high_contrast(palette):
        return _from_palette(palette)
    return DARK if palette.color(QPalette.ColorRole.Window).lightness() < 128 else LIGHT


def _palette_key(palette: QPalette) -> tuple[int, ...]:
    """What the tokens depend on: the palette's own key and the colours they are derived from."""
    role = QPalette.ColorRole
    roles = (role.Window, role.WindowText, role.Base, role.Button, role.ButtonText, role.Highlight)
    return (int(palette.cacheKey()), *(palette.color(r).rgba() for r in roles))


def current() -> Tokens:
    """Tokens for the application palette, cached until the palette changes (this is read while painting)."""
    global _cache
    palette = QGuiApplication.palette()
    key = _palette_key(palette)
    if _cache is None or _cache[0] != key:
        _cache = (key, tokens_for(palette))
    return _cache[1]


UI_FAMILIES = ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI")
MONO_FAMILIES = ("Cascadia Mono", "Consolas")

# Type scale, logical px (.claude/skills/ui-design/references/tokens.md).
TITLE_PX = 16
INPUT_PX = 15
BODY_PX = 14
META_PX = 13
SMALL_PX = 12
CODE_PX = 13

# Radii.
BAR_RADIUS = 26
CARD_RADIUS = 20
BLOCK_RADIUS = 10


def font(base: QFont, pixels: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    out = QFont(base)
    out.setFamilies([*UI_FAMILIES, *base.families()])
    out.setPixelSize(pixels)
    out.setWeight(weight)
    return out


def mono(base: QFont, pixels: int = CODE_PX) -> QFont:
    """Machine text: commands, paths, code."""
    out = QFont(base)
    out.setFamilies(list(MONO_FAMILIES))
    out.setStyleHint(QFont.StyleHint.Monospace)
    out.setPixelSize(pixels)
    out.setWeight(QFont.Weight.Normal)
    return out


def tabular(base: QFont) -> QFont:
    """Digits of equal width, so a countdown does not jiggle."""
    out = QFont(base)
    out.setFeature(QFont.Tag("tnum"), 1)
    return out


def paint_card(widget: QWidget, radius: float, *, focused: bool = False) -> None:
    """The opaque rounded surface with a hairline border. It fills the widget with no extra margin; depth is
    a soft darker edge inside the last two pixels, because a real shadow would change the window rect."""
    t = current()
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    r = min(radius, rect.height() / 2)
    body = rect
    if t.shadow_alpha > 0:
        painter.setPen(Qt.PenStyle.NoPen)
        for inset, share in ((0.0, 0.55), (1.0, 1.0)):
            shade = QColor(0, 0, 0)
            shade.setAlphaF(t.shadow_alpha * share)
            painter.setBrush(shade)
            painter.drawRoundedRect(rect.adjusted(0, 0, 0, -inset), r, r)
        body = rect.adjusted(0, 0, 0, -2)
    painter.setPen(QPen(t.ring if focused else t.border, 1.5 if focused else 1.0))
    painter.setBrush(t.surface)
    painter.drawRoundedRect(body, r, r)
    painter.end()


class Kind(Enum):
    SOLID = "solid"
    DANGER = "danger"
    NEUTRAL = "neutral"
    OUTLINE = "outline"
    GHOST = "ghost"
    TAB = "tab"  # quiet until checked, so a chosen tab never competes with the primary button


class Icon(Enum):
    NONE = "none"
    STOP = "stop"
    MIC = "mic"
    MINIMIZE = "minimize"
    SEND = "send"


RING_SPACE = 3  # logical px reserved around the body for the focus ring and the gap inside it
BODY_HEIGHT = 36


class PillButton(QPushButton):
    """A fully rounded button that paints itself from the tokens, with an offset keyboard focus ring.

    With text it is a pill (optionally with a leading icon); with an icon only it is a circle.
    """

    def __init__(self, text: str = "", *, kind: Kind = Kind.NEUTRAL, icon: Icon = Icon.NONE) -> None:
        super().__init__(text)
        self._kind = kind
        self._icon_kind = icon
        self.setFont(font(self.font(), META_PX, QFont.Weight.Medium))
        self.setMinimumHeight(BODY_HEIGHT + 2 * RING_SPACE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_kind(self, kind: Kind) -> None:
        """Change the emphasis only: size, text and behaviour stay exactly as they are."""
        if kind is not self._kind:
            self._kind = kind
            self.update()

    @property
    def kind(self) -> Kind:
        return self._kind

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
        filled = self._kind in (Kind.SOLID, Kind.DANGER) or (self.isChecked() and self._kind is not Kind.TAB)
        active = hovered or self.isDown()
        border: QColor | None = None
        fill: QColor | None
        if filled and self._kind is Kind.DANGER:
            fill = t.danger_hover if active else t.danger
            ink = t.danger_text
        elif filled:
            fill = t.solid_hover if active else t.solid
            ink = t.solid_text
        elif self._kind is Kind.GHOST:
            fill = t.control_hover if active else None
            ink = t.text
        elif self._kind is Kind.TAB:
            fill = t.control_hover if active else (t.control if self.isChecked() else None)
            ink = t.text if active or self.isChecked() else t.muted
        elif self._kind is Kind.OUTLINE:
            fill = t.control_hover if active else t.surface
            ink = t.text
            border = t.outline
        else:
            fill = t.control_hover if active else t.control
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
        painter.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)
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
            elif self._icon_kind is Icon.SEND:
                painter.drawLine(QPointF(0, 6.5), QPointF(0, -6.5))
                painter.drawPolyline([QPointF(-5.2, -1.3), QPointF(0, -6.5), QPointF(5.2, -1.3)])
        painter.restore()
