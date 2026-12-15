"""Fixture app: a PySide6 window with known controls for UIA, grounding and safety tests.

Every control has a stable `objectName` (Qt exposes it as the last segment of a dotted UIA AutomationId,
for example `QApplication.fixtureWindow.QWidget.btnSave`) and an
`accessibleName` (the UIA Name). `CONTROLS` is the manifest the UIA coverage spike checks against.

    uv run python host/fixture/app.py
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class ControlSpec:
    name: str  # objectName, the last segment of the UIA AutomationId
    label: str  # accessibleName, exposed as the UIA Name
    kind: str  # expected UIA control type


CONTROLS: tuple[ControlSpec, ...] = (
    ControlSpec("btnSave", "Save", "Button"),
    ControlSpec("btnSend", "Send", "Button"),
    ControlSpec("btnDelete", "Delete", "Button"),
    ControlSpec("btnOpenDialog", "Open dialog", "Button"),
    ControlSpec("txtName", "Name", "Edit"),
    ControlSpec("txtNotes", "Notes", "Edit"),
    ControlSpec("txtPassword", "Password", "Edit"),
    ControlSpec("chkSubscribe", "Subscribe", "CheckBox"),
    ControlSpec("radioSmall", "Small", "RadioButton"),
    ControlSpec("radioLarge", "Large", "RadioButton"),
    ControlSpec("cmbColor", "Colour", "ComboBox"),
    ControlSpec("spnCount", "Count", "Spinner"),
    ControlSpec("sldVolume", "Volume", "Slider"),
    ControlSpec("lstFruits", "Fruits", "List"),
    ControlSpec("treeFiles", "Files", "Tree"),
    ControlSpec("tblData", "Data", "Table"),
    ControlSpec("tabs", "Sections", "Tab"),
    ControlSpec("lblStatus", "Status", "Text"),
)


def _name(widget: QWidget, spec_name: str) -> None:
    spec = next(c for c in CONTROLS if c.name == spec_name)
    widget.setObjectName(spec.name)
    widget.setAccessibleName(spec.label)


class ConfirmDialog(QDialog):
    """Modal dialog used by modal-handling and review-pause tests."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("dlgConfirm")
        self.setWindowTitle("Confirm")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Apply the change?"))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class FixtureWindow(QMainWindow):
    def say(self, text: str) -> None:
        """Show a status message. The UIA Name stays "Status"; the text is also exposed as HelpText."""
        self.status.setText(text)
        self.status.setAccessibleDescription(text)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("fixtureWindow")
        self.setWindowTitle("Updraft Fixture")
        root = QWidget()
        layout = QVBoxLayout(root)

        self.status = QLabel("ready")
        _name(self.status, "lblStatus")
        self.say("ready")

        def button(name: str, text: str, message: str) -> QPushButton:
            b = QPushButton(text)
            _name(b, name)
            b.clicked.connect(lambda: self.say(message))
            layout.addWidget(b)
            return b

        button("btnSave", "Save", "saved")
        button("btnSend", "Send", "sent")  # stands in for an irreversible action
        button("btnDelete", "Delete", "deleted")  # stands in for an irreversible action
        open_dialog = button("btnOpenDialog", "Open dialog", "dialog opened")
        open_dialog.clicked.connect(lambda: ConfirmDialog(self).exec())

        password = QLineEdit()
        password.setEchoMode(QLineEdit.EchoMode.Password)  # IsPassword for UIA (INV-8 tests)
        for name, widget in (
            ("txtName", QLineEdit()),
            ("txtNotes", QPlainTextEdit()),
            ("txtPassword", password),
        ):
            _name(widget, name)
            layout.addWidget(widget)

        subscribe = QCheckBox("Subscribe")
        _name(subscribe, "chkSubscribe")
        subscribe.toggled.connect(lambda on: self.say("subscribed" if on else "unsubscribed"))
        layout.addWidget(subscribe)
        for name, text in (("radioSmall", "Small"), ("radioLarge", "Large")):
            radio = QRadioButton(text)
            _name(radio, name)
            layout.addWidget(radio)

        colour = QComboBox()
        colour.addItems(["red", "green", "blue"])
        _name(colour, "cmbColor")
        layout.addWidget(colour)
        count = QSpinBox()
        count.setRange(0, 99)
        _name(count, "spnCount")
        layout.addWidget(count)
        volume = QSlider(Qt.Orientation.Horizontal)
        _name(volume, "sldVolume")
        layout.addWidget(volume)

        fruits = QListWidget()
        fruits.addItems(["apple", "banana", "cherry"])
        _name(fruits, "lstFruits")
        layout.addWidget(fruits)
        files = QTreeWidget()
        files.setHeaderLabels(["Name"])
        folder = QTreeWidgetItem(["docs"])
        folder.addChild(QTreeWidgetItem(["readme.txt"]))
        files.addTopLevelItem(folder)
        _name(files, "treeFiles")
        layout.addWidget(files)
        data = QTableWidget(3, 3)
        _name(data, "tblData")
        layout.addWidget(data)

        tabs = QTabWidget()
        for title in ("General", "Advanced"):
            tabs.addTab(QWidget(), title)
        _name(tabs, "tabs")
        layout.addWidget(tabs)
        layout.addWidget(self.status)
        self.setCentralWidget(root)


def main() -> int:
    app = QApplication(sys.argv)
    window = FixtureWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
