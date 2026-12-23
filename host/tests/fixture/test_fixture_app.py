from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from fixture.app import CONTROLS, ConfirmDialog, FixtureWindow
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def window(qapp: QApplication) -> FixtureWindow:
    return FixtureWindow()


def test_manifest_names_are_unique() -> None:
    names = [c.name for c in CONTROLS]
    labels = [c.label for c in CONTROLS]
    assert len(set(names)) == len(names)
    assert len(set(labels)) == len(labels)


def test_every_manifest_control_exists_with_its_accessible_name(window: FixtureWindow) -> None:
    for spec in CONTROLS:
        widget = window.findChild(QWidget, spec.name)
        assert widget is not None, spec.name
        assert widget.accessibleName() == spec.label, spec.name


def test_password_field_hides_what_is_typed(window: FixtureWindow) -> None:
    field = window.findChild(QLineEdit, "txtPassword")
    assert field is not None
    assert field.echoMode() == QLineEdit.EchoMode.Password


@pytest.mark.parametrize(
    ("button", "status"), [("btnSave", "saved"), ("btnSend", "sent"), ("btnDelete", "deleted")]
)
def test_buttons_report_their_action_in_the_status_label(
    window: FixtureWindow, button: str, status: str
) -> None:
    window.findChild(QPushButton, button).click()  # type: ignore[union-attr]
    assert window.findChild(QLabel, "lblStatus").text() == status  # type: ignore[union-attr]


def test_status_text_is_also_exposed_as_the_accessible_description(window: FixtureWindow) -> None:
    window.findChild(QPushButton, "btnSave").click()  # type: ignore[union-attr]
    label = window.findChild(QLabel, "lblStatus")
    assert label is not None
    assert label.accessibleName() == "Status"
    assert label.accessibleDescription() == "saved"


def test_checkbox_updates_status(window: FixtureWindow) -> None:
    window.findChild(QCheckBox, "chkSubscribe").setChecked(True)  # type: ignore[union-attr]
    assert window.findChild(QLabel, "lblStatus").text() == "subscribed"  # type: ignore[union-attr]


def test_confirm_dialog_has_ok_and_cancel(window: FixtureWindow) -> None:
    dialog = ConfirmDialog(window)
    texts = {b.text().replace("&", "") for b in dialog.findChildren(QPushButton)}
    assert {"OK", "Cancel"} <= texts
