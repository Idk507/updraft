"""Drag a whole window by pressing on one of its widgets.

A hand-made move rather than the system's: it works the same for a window that never takes focus (the
overlay windows do not), reports every step, and can be tested with plain mouse events. The window is kept
on a screen while it moves (``constrain``), so Stop can never be dragged out of reach (INV-3).
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget


class DragMove:
    def __init__(self, widget: QWidget) -> None:
        self._widget = widget
        self.constrain: Callable[[QRect], QRect] | None = None
        self.on_step: Callable[[], None] | None = None
        self._press: QPoint | None = None
        self._origin = QPoint()
        self.dragging = False

    def press(self, event: QMouseEvent) -> bool:
        """Start tracking a left press. Returns whether it was one."""
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        self._press = event.globalPosition().toPoint()
        self._origin = self._widget.window().pos()
        self.dragging = False
        return True

    def move(self, event: QMouseEvent) -> bool:
        """Follow the pointer. Returns whether the window is being dragged."""
        if self._press is None:
            return False
        here = event.globalPosition().toPoint()
        if not self.dragging:
            if (here - self._press).manhattanLength() < QApplication.startDragDistance():
                return False
            self.dragging = True
        window = self._widget.window()
        rect = QRect(self._origin + (here - self._press), window.size())
        if self.constrain is not None:
            rect = self.constrain(rect)
        window.move(rect.topLeft())
        if self.on_step is not None:
            self.on_step()
        return True

    def release(self, event: QMouseEvent) -> bool:
        """Stop tracking. Returns True if this was a drag (so the release is not also a click)."""
        _ = event
        dragged = self.dragging
        self._press, self.dragging = None, False
        return dragged
