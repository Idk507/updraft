"""Shared widget styling. Every colour is a palette role, so light, dark and high-contrast follow the system.

Why a stylesheet at all: the native Fusion focus ring is hard to see on default buttons, and the QA matrix
(`updraft_host.ui.qa`) fails any control that looks identical when focused. A 2 px ring in the palette's
highlight colour is visible in every theme and is the one place the focus look is defined.

No colour literals here. If a design needs one, add a palette role in the theme code instead.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

STYLESHEET = """
QPushButton {
    background: palette(button);
    color: palette(button-text);
    border: 1px solid palette(mid);
    border-radius: 6px;
    padding: 4px 12px;
    outline: none;
}
QPushButton:hover { border-color: palette(highlight); }
QPushButton:pressed { background: palette(midlight); }
QPushButton:checked { border: 2px solid palette(highlight); }
QPushButton:focus { border: 2px solid palette(highlight); }
QPushButton:disabled { color: palette(placeholder-text); }
QLineEdit {
    background: palette(base);
    color: palette(text);
    border: 1px solid palette(mid);
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: palette(highlight);
    selection-color: palette(highlighted-text);
}
QLineEdit:focus { border: 2px solid palette(highlight); }
"""


def apply(widget: QWidget) -> None:
    widget.setStyleSheet(STYLESHEET)
