"""Reference widgets for the QA harness: one that should pass every check and deliberately broken ones.

The broken ones prove the harness really catches each class of problem; they are also the shortest
example of how a factory takes its strings through `scenario.t(...)`.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from updraft_host.ui.qa.matrix import Scenario


def _window(*children: QWidget, width: int | None = None) -> QWidget:
    root = QWidget()
    layout = QVBoxLayout(root)
    for child in children:
        layout.addWidget(child)
    if width is not None:
        root.setFixedWidth(width)
    return root


def _button(text: str, name: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setMinimumHeight(36)
    if name:
        b.setObjectName(name)
    return b


def good_window(s: Scenario) -> QWidget:
    label = QLabel(s.t("Status"))
    label.setWordWrap(True)
    field = QLineEdit()
    field.setObjectName("field")
    field.setAccessibleName("Command")
    field.setMinimumHeight(36)
    placeholder = s.t("Type a command")
    field.setPlaceholderText(placeholder)
    field.setMinimumWidth(
        field.fontMetrics().horizontalAdvance(placeholder) + 32
    )  # size to the text, any language
    return _window(label, field, _button(s.t("Save"), "save"), _button(s.t("Cancel"), "cancel"))


def low_contrast_window(s: Scenario) -> QWidget:
    label = QLabel(s.t("Faint text"))
    label.setObjectName("faint")
    label.setStyleSheet("color: #8a8a8a; background: #9a9a9a;")
    label.setAutoFillBackground(True)
    return _window(label)


def dark_only_failure_window(s: Scenario) -> QWidget:
    """Hard-codes dark text, so it reads fine on the light theme and disappears on dark ones."""
    label = QLabel(s.t("Hard-coded colour"))
    label.setObjectName("hardcoded")
    label.setStyleSheet("color: #222222;")
    return _window(label)


def clipped_window(s: Scenario) -> QWidget:
    button = _button(s.t("Save all of the changes now"), "clipped")
    button.setFixedWidth(60)
    return _window(button)


def clipped_placeholder_window(s: Scenario) -> QWidget:
    field = QLineEdit()
    field.setObjectName("narrow")
    field.setAccessibleName("Command")
    field.setMinimumHeight(36)
    field.setFixedWidth(90)
    field.setPlaceholderText(s.t("Ask Updraft to do something"))
    return _window(field)


def tiny_target_window(s: Scenario) -> QWidget:
    button = QPushButton("x")
    button.setObjectName("tiny")
    button.setFixedSize(16, 16)
    return _window(button, _button(s.t("Ok")))


def unnamed_icon_button_window(s: Scenario) -> QWidget:
    button = _button("", "icon-only")
    button.setFixedSize(36, 36)
    return _window(button)


def no_tab_focus_window(s: Scenario) -> QWidget:
    button = _button(s.t("Mouse only"), "mouse-only")
    button.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    return _window(button)


class _FlatButton(QPushButton):
    """Custom-painted button that ignores focus, the classic way to lose the keyboard focus ring."""

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#dddddd"))
        painter.setPen(QColor("#111111"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


def no_focus_indicator_window(s: Scenario) -> QWidget:
    button = _FlatButton(s.t("Looks the same"))
    button.setObjectName("no-ring")
    button.setMinimumHeight(36)
    return _window(button)
