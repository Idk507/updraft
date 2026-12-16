"""The tray icon: Updraft keeps running for the hotkey while its bar is hidden."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def _icon() -> QIcon:
    image = QPixmap(64, 64)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#111111"))
    painter.drawEllipse(QRectF(2, 2, 60, 60))
    pen = QPen(QColor("#ffffff"), 6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(32, 46, 32, 19)
    painter.drawLine(32, 18, 20, 31)
    painter.drawLine(32, 18, 44, 31)
    painter.end()
    return QIcon(image)


class Tray:
    def __init__(
        self,
        show: Callable[[], None],
        settings: Callable[[], None],
        quit_app: Callable[[], None],
        hotkey: str,
    ) -> None:
        self.available = QSystemTrayIcon.isSystemTrayAvailable()
        self._icon = QSystemTrayIcon(_icon())
        hint = f"Updraft. Hold {hotkey} to talk, tap it to type." if hotkey else "Updraft"
        self._icon.setToolTip(hint)
        self._menu = QMenu()
        for label, action in (("Show Updraft", show), ("Settings", settings), ("Quit Updraft", quit_app)):
            item = QAction(label, self._menu)
            item.triggered.connect(action)
            self._menu.addAction(item)
        self._icon.setContextMenu(self._menu)

        def clicked(reason: QSystemTrayIcon.ActivationReason) -> None:
            if reason in (
                QSystemTrayIcon.ActivationReason.Trigger,
                QSystemTrayIcon.ActivationReason.DoubleClick,
            ):
                show()

        self._icon.activated.connect(clicked)
        if self.available:
            self._icon.show()

    def close(self) -> None:
        self._icon.hide()
