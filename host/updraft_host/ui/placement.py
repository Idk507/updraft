"""Where windows go: pure geometry on rectangles, so the rules are testable without a screen.

Every function takes the usable area of one screen (the part the taskbar leaves free). Nothing here moves
a window; `OverlayShell` does, after it has checked the result.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QGuiApplication


@dataclass(frozen=True)
class Area:
    name: str
    rect: QRect


FALLBACK = Area("", QRect(0, 0, 1280, 720))


def screen_areas() -> list[Area]:
    """The usable area of every screen, primary first. Never empty."""
    screens = QGuiApplication.screens()
    primary = QGuiApplication.primaryScreen()
    screens.sort(key=lambda s: s is not primary)
    areas = [Area(s.name(), s.availableGeometry()) for s in screens]
    return areas or [FALLBACK]


def _distance(rect: QRect, point: QPoint) -> int:
    dx = max(rect.left() - point.x(), 0, point.x() - rect.right())
    dy = max(rect.top() - point.y(), 0, point.y() - rect.bottom())
    return dx * dx + dy * dy


def pick_area(areas: list[Area], *, point: QPoint | None = None, name: str = "") -> Area:
    """The screen called ``name`` if it is still there, else the one holding ``point``, else the nearest one,
    else the first (the primary)."""
    if name:
        for area in areas:
            if area.name == name:
                return area
    if point is not None:
        for area in areas:
            if area.rect.contains(point):
                return area
        return min(areas, key=lambda a: _distance(a.rect, point))
    return areas[0]


def clamp(rect: QRect, area: QRect) -> QRect:
    """``rect`` moved (never resized) to lie inside ``area``. If it is bigger, its top-left corner is kept on
    screen."""
    x = min(max(rect.x(), area.left()), area.right() + 1 - rect.width())
    y = min(max(rect.y(), area.top()), area.bottom() + 1 - rect.height())
    return QRect(max(x, area.left()), max(y, area.top()), rect.width(), rect.height())


def nearest_edge(rect: QRect, area: QRect) -> str:
    gaps = {
        "left": rect.left() - area.left(),
        "right": area.right() - rect.right(),
        "top": rect.top() - area.top(),
        "bottom": area.bottom() - rect.bottom(),
    }
    return min(gaps, key=lambda edge: gaps[edge])


def along(rect: QRect, edge: str, area: QRect, margin: int) -> float:
    """How far (0..1) ``rect`` is along the free span of ``edge``."""
    if edge in ("left", "right"):
        span = area.height() - rect.height() - 2 * margin
        pos = rect.top() - area.top() - margin
    else:
        span = area.width() - rect.width() - 2 * margin
        pos = rect.left() - area.left() - margin
    return 0.5 if span <= 0 else min(1.0, max(0.0, pos / span))


def edge_rect(edge: str, fraction: float, size: QSize, area: QRect, margin: int) -> QRect:
    """The rectangle of ``size`` sitting on ``edge`` of ``area``, ``fraction`` of the way along it."""
    w, h = size.width(), size.height()
    if edge in ("left", "right"):
        span = max(area.height() - h - 2 * margin, 0)
        y = area.top() + margin + round(span * fraction)
        x = area.left() + margin if edge == "left" else area.right() + 1 - margin - w
    else:
        span = max(area.width() - w - 2 * margin, 0)
        x = area.left() + margin + round(span * fraction)
        y = area.top() + margin if edge == "top" else area.bottom() + 1 - margin - h
    return clamp(QRect(x, y, w, h), area)


def snap(rect: QRect, area: QRect, margin: int) -> tuple[str, float, QRect]:
    """Where a dropped orb ends up: the nearest edge, and the same place along it."""
    edge = nearest_edge(rect, area)
    fraction = along(rect, edge, area, margin)
    return edge, fraction, edge_rect(edge, fraction, rect.size(), area, margin)


def beside(anchor: QRect, size: QSize, area: QRect, gap: int) -> QRect:
    """A window of ``size`` next to ``anchor``, on the side that has the room, level with it."""
    w, h = size.width(), size.height()
    toward_left = anchor.center().x() > area.center().x()
    x = anchor.left() - gap - w if toward_left else anchor.right() + 1 + gap
    if x < area.left() or x + w > area.right() + 1:  # no room sideways: above or below
        x = anchor.center().x() - w // 2
        below = anchor.center().y() < area.center().y()
        y = anchor.bottom() + 1 + gap if below else anchor.top() - gap - h
        return clamp(QRect(x, y, w, h), area)
    y = anchor.center().y() - h // 2
    return clamp(QRect(x, y, w, h), area)


def next_to(anchor: QRect, size: QSize, area: QRect, gap: int) -> QRect:
    """A card for ``anchor``: below it, else above, else beside it, so it never sits on top of what it belongs
    to. If nothing fits, the position that overlaps least."""
    w, h = size.width(), size.height()
    cx = min(max(anchor.center().x() - w // 2, area.left()), area.right() + 1 - w)  # slid sideways to fit
    candidates = [
        QRect(cx, anchor.bottom() + 1 + gap, w, h),
        QRect(cx, anchor.top() - gap - h, w, h),
        QRect(anchor.right() + 1 + gap, anchor.center().y() - h // 2, w, h),
        QRect(anchor.left() - gap - w, anchor.center().y() - h // 2, w, h),
    ]
    for candidate in candidates:
        if area.contains(candidate):
            return candidate
    best = min(
        (clamp(c, area) for c in candidates),
        key=lambda r: (lambda i: i.width() * i.height() if i.isValid() else 0)(r.intersected(anchor)),
    )
    return best
