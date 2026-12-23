"""Automated UI quality checks for Qt widget trees. Development tooling: never imported by the product.

Each check returns `Finding`s instead of raising, so one run reports everything wrong with a window.
Thresholds follow WCAG 2.2 AA: text contrast 4.5:1 (3:1 for large text), pointer targets at least 24 px.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollBar,
    QTextEdit,
    QWidget,
)

INTERACTIVE = (
    QAbstractButton,
    QComboBox,
    QAbstractSlider,
    QAbstractSpinBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QAbstractItemView,
)
NEEDS_OWN_NAME = (
    QComboBox,
    QAbstractSlider,
    QAbstractSpinBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QAbstractItemView,
)


@dataclass(frozen=True)
class Finding:
    check: str
    severity: str  # "error" | "warn"
    widget: str
    message: str
    scenario: str = ""


@dataclass(frozen=True)
class Thresholds:
    min_contrast: float = 4.5
    min_contrast_large: float = 3.0
    min_target_px: int = 24
    warn_target_px: int = 32


def _label(w: QWidget) -> str:
    return w.objectName() or w.accessibleName() or type(w).__name__


def _is_internal(w: QWidget, root: QWidget) -> bool:
    """Parts Qt creates inside composite widgets (spin box line edit, scroll bars, view viewports)."""
    if isinstance(w, QScrollBar) or w.objectName().startswith("qt_"):
        return True
    parent = w.parentWidget()
    while parent is not None and parent is not root:
        if isinstance(parent, INTERACTIVE):
            return True
        parent = parent.parentWidget()
    return False


def interactive_widgets(root: QWidget) -> list[QWidget]:
    found: list[QWidget] = []
    for w in root.findChildren(QWidget):
        if isinstance(w, INTERACTIVE) and w.isVisible() and not _is_internal(w, root):
            found.append(w)
    return found


def _luminance(rgb: NDArray[np.float64]) -> NDArray[np.float64]:
    lin = np.where(rgb <= 0.03928, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la = float(_luminance(np.array(a, dtype=np.float64) / 255.0))
    lb = float(_luminance(np.array(b, dtype=np.float64) / 255.0))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _to_array(img: QImage) -> NDArray[np.uint8]:
    img = img.convertToFormat(QImage.Format.Format_RGB32)
    height, width = img.height(), img.width()
    raw = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.bytesPerLine() * height)
    return raw.reshape(height, img.bytesPerLine() // 4, 4)[:, :width, [2, 1, 0]].copy()


def window_pixels(window: QWidget) -> tuple[NDArray[np.uint8], float]:
    image = window.grab().toImage()
    return _to_array(image), float(image.devicePixelRatio())


def _crop(
    pixels: NDArray[np.uint8], dpr: float, window: QWidget, w: QWidget, inset: int = 3
) -> NDArray[np.uint8]:
    top_left = w.mapTo(window, QPoint(0, 0))
    pad = round(inset * dpr)
    x0, y0 = round(top_left.x() * dpr) + pad, round(top_left.y() * dpr) + pad
    x1, y1 = round((top_left.x() + w.width()) * dpr) - pad, round((top_left.y() + w.height()) * dpr) - pad
    return pixels[max(y0, 0) : max(y1, 0), max(x0, 0) : max(x1, 0)]


def text_contrast(region: NDArray[np.uint8]) -> float | None:
    """Contrast between the dominant colour (background) and the colour farthest from it (text).
    None when the region holds a single colour, which means no text was drawn."""
    if region.size == 0:
        return None
    flat = region.reshape(-1, 3).astype(np.int64)
    packed = (flat[:, 0] << 16) | (flat[:, 1] << 8) | flat[:, 2]
    values, counts = np.unique(packed, return_counts=True)
    if len(values) < 2:
        return None
    colours = (
        np.stack([(values >> 16) & 255, (values >> 8) & 255, values & 255], axis=1).astype(np.float64) / 255.0
    )
    lum = _luminance(colours)
    bg = int(np.argmax(counts))
    ratios = (np.maximum(lum, lum[bg]) + 0.05) / (np.minimum(lum, lum[bg]) + 0.05)
    return float(ratios.max())


def _has_text(w: QWidget) -> bool:
    if isinstance(w, QLabel):
        return bool(w.text().strip()) and w.pixmap().isNull()
    if isinstance(w, QAbstractButton):
        return bool(w.text().strip())
    if isinstance(w, QLineEdit):
        return bool(w.text().strip())
    if isinstance(w, QComboBox):
        return bool(w.currentText().strip())
    return False


def _is_large_text(w: QWidget) -> bool:
    font = w.font()
    px = font.pixelSize() if font.pixelSize() > 0 else round(font.pointSizeF() * 96 / 72)
    return px >= 24 or (font.bold() and px >= 19)


def check_contrast(
    root: QWidget, scenario: str, th: Thresholds, pixels: NDArray[np.uint8], dpr: float
) -> list[Finding]:
    out: list[Finding] = []
    for w in root.findChildren(QWidget):
        if not w.isVisible() or not w.isEnabled() or not _has_text(w) or _is_internal(w, root):
            continue
        ratio = text_contrast(_crop(pixels, dpr, root, w))
        needed = th.min_contrast_large if _is_large_text(w) else th.min_contrast
        if ratio is None:
            out.append(Finding("text-visible", "error", _label(w), "no text pixels drawn", scenario))
        elif ratio < needed:
            out.append(
                Finding(
                    "contrast", "error", _label(w), f"text contrast {ratio:.2f}:1, needs {needed}:1", scenario
                )
            )
    return out


def check_clipping(root: QWidget, scenario: str) -> list[Finding]:
    out: list[Finding] = []
    for w in root.findChildren(QWidget):
        if (
            not w.isVisible()
            or _is_internal(w, root)
            or not (isinstance(w, INTERACTIVE) or isinstance(w, QLabel))
        ):
            continue
        hint = w.minimumSizeHint()
        # A button's own minimum hint is a generous 80 px; what matters is whether its text and padding fit.
        if isinstance(w, QAbstractButton):
            text = w.text().replace("&", "")
            needed = w.fontMetrics().horizontalAdvance(text) + 12 if text else 0
            if needed > w.width():
                out.append(
                    Finding(
                        "clipping",
                        "error",
                        _label(w),
                        f"text needs {needed}px, widget is {w.width()}px",
                        scenario,
                    )
                )
        elif w.width() < hint.width() - 1 or w.height() < hint.height() - 1:
            out.append(
                Finding(
                    "clipping",
                    "error",
                    _label(w),
                    f"{w.width()}x{w.height()} is smaller than its minimum {hint.width()}x{hint.height()}",
                    scenario,
                )
            )
            continue
        if isinstance(w, QLineEdit) and not w.text() and w.placeholderText():
            if w.fontMetrics().horizontalAdvance(w.placeholderText()) + 20 > w.width():
                out.append(Finding("clipping", "error", _label(w), "placeholder text is cut off", scenario))
        if isinstance(w, QLabel) and not w.wordWrap():
            text = w.text().replace("&", "")
            if text and w.fontMetrics().horizontalAdvance(text) > w.width():
                out.append(Finding("clipping", "error", _label(w), "text is wider than the widget", scenario))
        parent = w.parentWidget()
        if parent is not None and not parent.rect().contains(w.geometry()):
            out.append(Finding("overflow", "error", _label(w), "extends outside its parent", scenario))
    return out


def check_targets(root: QWidget, scenario: str, th: Thresholds) -> list[Finding]:
    out: list[Finding] = []
    for w in interactive_widgets(root):
        if isinstance(w, QAbstractItemView | QPlainTextEdit | QTextEdit):
            continue
        smallest = min(w.width(), w.height())
        if smallest < th.min_target_px:
            out.append(
                Finding(
                    "target-size", "error", _label(w), f"{smallest}px is below {th.min_target_px}px", scenario
                )
            )
        elif smallest < th.warn_target_px:
            out.append(
                Finding(
                    "target-size",
                    "warn",
                    _label(w),
                    f"{smallest}px is below the comfortable {th.warn_target_px}px",
                    scenario,
                )
            )
    return out


def check_names(root: QWidget, scenario: str) -> list[Finding]:
    out: list[Finding] = []
    for w in interactive_widgets(root):
        named = bool(w.accessibleName().strip())
        if isinstance(w, QAbstractButton):
            named = named or bool(w.text().replace("&", "").strip())
        if not named:
            kind = "icon-only buttons and " if isinstance(w, QAbstractButton) else ""
            out.append(
                Finding(
                    "accessible-name",
                    "error",
                    _label(w),
                    f"no accessible name; {kind}inputs need one",
                    scenario,
                )
            )
    return out


def check_keyboard(root: QWidget, scenario: str) -> list[Finding]:
    out: list[Finding] = []
    chain: set[QWidget] = set()
    current: QWidget | None = root.nextInFocusChain()
    while current is not None and current is not root and current not in chain:
        chain.add(current)
        current = current.nextInFocusChain()
    for w in interactive_widgets(root):
        if not w.isEnabled():
            continue
        if not (w.focusPolicy() & Qt.FocusPolicy.TabFocus):
            out.append(Finding("keyboard", "error", _label(w), "cannot be reached with Tab", scenario))
        elif w not in chain:
            out.append(
                Finding("keyboard", "error", _label(w), "is not in the window's focus chain", scenario)
            )
    return out


def _settle() -> None:
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def check_focus_visible(root: QWidget, scenario: str) -> list[Finding]:
    """Pressing Tab onto a control must change how it looks. Real key presses are used because Qt only draws
    a keyboard focus ring after keyboard navigation, not after a programmatic setFocus().
    One warning is reported if some tab stops could not be reached or verified on this platform."""
    out: list[Finding] = []
    targets = [
        w for w in interactive_widgets(root) if w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus
    ]
    root.activateWindow()
    _settle()
    verified: set[QWidget] = set()
    for _ in range(len(targets) + 2):
        before, dpr = window_pixels(root)
        QTest.keyClick(root, Qt.Key.Key_Tab)
        _settle()
        current = QApplication.focusWidget()
        owner = (
            next((t for t in targets if t is current or t.isAncestorOf(current)), None) if current else None
        )
        if owner is None or owner in verified:
            continue
        verified.add(owner)
        after, _ = window_pixels(root)
        if np.array_equal(_crop(before, dpr, root, owner, inset=0), _crop(after, dpr, root, owner, inset=0)):
            out.append(
                Finding("focus-visible", "error", _label(owner), "looks identical when focused", scenario)
            )
    missing = len(targets) - len(verified)
    if missing:
        out.append(
            Finding(
                "focus-visible",
                "warn",
                "window",
                f"{missing} control(s) not reached by Tab key presses",
                scenario,
            )
        )
    return out


CHROME_FLAGS = (Qt.WindowType.FramelessWindowHint, Qt.WindowType.WindowStaysOnTopHint)


def _check_window_class(w: QWidget, scenario: str) -> list[Finding]:
    out: list[Finding] = []
    for flag in CHROME_FLAGS:
        if not (w.windowFlags() & flag):
            out.append(Finding("overlay", "error", _label(w), f"missing window flag {flag.name}", scenario))
    if w.windowType() != Qt.WindowType.Tool:  # window types share bits, so compare the type, not a mask
        out.append(Finding("overlay", "error", _label(w), "must be a Tool window", scenario))
    if not w.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating):
        out.append(
            Finding("overlay", "error", _label(w), "missing attribute WA_ShowWithoutActivating", scenario)
        )
    return out


def check_passive_overlay_flags(w: QWidget, scenario: str = "") -> list[Finding]:
    """Class 1, passive overlay (highlights, circles, the companion cursor): click-through, no focus.
    INV-11 window part. Capture exclusion (SetWindowDisplayAffinity) needs a real handle: desktop test."""
    out = _check_window_class(w, scenario)
    if not (w.windowFlags() & Qt.WindowType.WindowTransparentForInput):
        out.append(
            Finding("overlay", "error", _label(w), "missing window flag WindowTransparentForInput", scenario)
        )
    if not w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
        out.append(
            Finding("overlay", "error", _label(w), "missing attribute WA_TranslucentBackground", scenario)
        )
    if w.focusPolicy() != Qt.FocusPolicy.NoFocus:
        out.append(Finding("overlay", "error", _label(w), "overlay must not accept focus", scenario))
    return out


def check_interactive_chrome_flags(w: QWidget, scenario: str = "") -> list[Finding]:
    """Class 2, interactive chrome (command bar, review pill): must take clicks, so NOT click-through,
    but it still never steals focus on appearing and is still excluded from capture (desktop test).
    Making Stop or Confirm click-through would be a bug, so that is checked too."""
    out = _check_window_class(w, scenario)
    if w.windowFlags() & Qt.WindowType.WindowTransparentForInput:
        out.append(Finding("overlay", "error", _label(w), "interactive chrome must accept clicks", scenario))
    return out


check_overlay_flags = check_passive_overlay_flags  # old name, kept for the passive case


def check_tree(
    root: QWidget, scenario: str = "", th: Thresholds | None = None, *, focus: bool = True
) -> list[Finding]:
    th = th or Thresholds()
    pixels, dpr = window_pixels(root)
    findings = [
        *check_contrast(root, scenario, th, pixels, dpr),
        *check_clipping(root, scenario),
        *check_targets(root, scenario, th),
        *check_names(root, scenario),
        *check_keyboard(root, scenario),
    ]
    if focus:
        findings += check_focus_visible(root, scenario)
    return findings
