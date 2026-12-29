"""The Settings window, with a fake key store and a fake checker: nothing is saved and nothing is called."""

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLineEdit
from updraft_host import keys, preferences
from updraft_host.ui.settings import SettingsDialog

PLACEHOLDER = "nvapi-placeholder-for-tests"


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    box: list[str] = []

    class Store:
        def get_password(self, *_: Any) -> str | None:
            return box[0] if box else None

        def set_password(self, _service: str, _account: str, value: str) -> None:
            box[:] = [value]

        def delete_password(self, *_: Any) -> None:
            box.clear()

    monkeypatch.setattr(keys, "_store", Store)
    monkeypatch.setattr(keys, "_from_env", "")
    monkeypatch.setenv(preferences.PATH_ENV, str(tmp_path / "settings.json"))
    return box


@pytest.fixture
def make(app: QApplication, saved: list[str]) -> Iterator[Any]:
    made: list[SettingsDialog] = []

    def build(checker: Any = lambda key: "This key works.") -> SettingsDialog:
        dialog = SettingsDialog(hotkey="Ctrl+Alt+U", checker=checker)
        dialog.show()
        made.append(dialog)
        return dialog

    yield build
    for dialog in made:
        dialog.close()
        dialog.deleteLater()
    app.processEvents()


def test_with_no_key_it_asks_for_one_and_will_not_save_without(make: Any, saved: list[str]) -> None:
    dialog = make()
    dialog.save.click()
    assert dialog.isVisible()
    assert dialog.result_line.text() == "Paste your API key first."
    assert not saved


def test_saving_stores_the_key_and_clears_the_field(make: Any, saved: list[str]) -> None:
    dialog = make()
    dialog.field.setText(f"  {PLACEHOLDER}  ")
    dialog.save.click()
    assert saved == [PLACEHOLDER]
    assert dialog.changed and not dialog.isVisible() and dialog.field.text() == ""


def test_cancel_saves_nothing(make: Any, saved: list[str]) -> None:
    dialog = make()
    before = preferences.load().mode
    dialog.field.setText(PLACEHOLDER)
    (dialog.watch if before == "drive" else dialog.drive).setChecked(True)  # the other one
    dialog.cancel.click()
    assert not saved and not dialog.changed and preferences.load().mode == before


def test_opening_and_saving_with_nothing_changed_needs_no_restart(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    dialog.save.click()
    assert not dialog.isVisible() and not dialog.changed


def test_changing_only_the_mode(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    assert dialog.drive.isChecked()  # Updraft acts by default
    dialog.watch.setChecked(True)
    dialog.save.click()
    assert dialog.changed and preferences.load().mode == "watch" and saved == [PLACEHOLDER]


def test_the_two_modes_are_named_in_plain_words(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    assert dialog.drive.text() == "Act on my computer"
    assert dialog.watch.text() == "Watch only: suggest, never act"


@pytest.mark.safety
def test_inv9_a_saved_key_is_never_put_on_screen(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    assert dialog.field.text() == ""
    assert dialog.field.echoMode() is QLineEdit.EchoMode.Password
    from PySide6.QtWidgets import QLabel

    shown = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert PLACEHOLDER not in shown + dialog.field.placeholderText()


def test_remove_forgets_the_key(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    assert dialog.remove.isVisible()
    dialog.remove.click()
    assert not saved and dialog.changed and not dialog.remove.isVisible()


def _wait(app: QApplication, until: Any) -> None:
    deadline = time.monotonic() + 3
    while not until() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_test_key_shows_what_the_checker_found(make: Any, app: QApplication) -> None:
    asked: list[str] = []

    def checker(key: str) -> str:
        asked.append(key)
        return "NVIDIA did not accept this key."

    dialog = make(checker)
    dialog.field.setText(PLACEHOLDER)
    dialog.test.click()
    _wait(app, lambda: "did not accept" in dialog.result_line.text())
    assert asked == [PLACEHOLDER]
    assert dialog.result_line.text() == "NVIDIA did not accept this key."


def test_an_answer_about_text_that_has_since_changed_is_dropped(make: Any, app: QApplication) -> None:
    dialog = make()
    dialog.field.setText(PLACEHOLDER)
    number = dialog._check_number
    dialog.field.setText(PLACEHOLDER + "2")
    dialog._show_check(number, "This key works.")
    assert dialog.result_line.text() == ""


def test_something_that_is_not_a_key_is_not_sent_anywhere(make: Any) -> None:
    def checker(key: str) -> str:
        raise AssertionError("should not be called")

    dialog = make(checker)
    dialog.field.setText("not a key")
    dialog.test.click()
    assert "does not look like" in dialog.result_line.text()


def test_read_answers_aloud_is_off_until_chosen_and_needs_no_restart(make: Any, saved: list[str]) -> None:
    saved.append(PLACEHOLDER)
    dialog = make()
    assert dialog.read_aloud.text() == "Read answers aloud" and not dialog.read_aloud.isChecked()
    dialog.read_aloud.setChecked(True)
    dialog.save.click()
    assert preferences.load().read_aloud and preferences.load().mode == "drive" and not dialog.changed
    assert make().read_aloud.isChecked()
