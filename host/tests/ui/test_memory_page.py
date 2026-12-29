"""The Memory tab of Settings, on throwaway files only: the real profile is never read or written."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from updraft_host import keys, preferences
from updraft_host.ui.settings import SettingsDialog

FILE = "# mine\r\n\r\n- one\r\n  - indented note\r\n- two\r\n-not a fact\r\n- two\r\nlast line"


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def make(app: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    monkeypatch.setattr(keys, "current", lambda: ("", keys.Source.NONE))
    monkeypatch.setenv(preferences.PATH_ENV, str(tmp_path / "settings.json"))
    made: list[SettingsDialog] = []

    def build() -> SettingsDialog:
        dialog = SettingsDialog(folder=tmp_path)
        dialog.show()
        dialog.memory_tab.click()
        app.processEvents()
        made.append(dialog)
        return dialog

    yield build
    for dialog in made:
        dialog.close()
        dialog.deleteLater()
    app.processEvents()


def _memory(tmp_path: Path, content: str = FILE) -> Path:
    path = tmp_path / "updraft-memory.md"
    path.write_bytes(content.encode("utf-8"))
    return path


def test_nothing_is_read_until_the_tab_is_opened(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keys, "current", lambda: ("", keys.Source.NONE))
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"read {self}"))
    dialog = SettingsDialog()
    dialog.show()
    app.processEvents()
    assert dialog.memory.sections == []
    dialog.close()


def test_it_lists_the_facts_and_hides_routines_without_a_file(make: Any, tmp_path: Path) -> None:
    _memory(tmp_path)
    memory, routines = make().memory.sections
    assert memory.entries == ["one", "two", "two"]
    assert memory.isVisible() and not routines.isVisible()


def test_deleting_one_leaves_every_other_byte(make: Any, tmp_path: Path) -> None:
    path = _memory(tmp_path)
    memory = make().memory.sections[0]
    memory.delete_buttons[1].click()
    assert path.read_bytes() == FILE.replace("- two\r\n", "", 1).encode()
    assert memory.entries == ["one", "two"]


def test_enter_on_a_delete_button_deletes_and_keeps_the_window(make: Any, tmp_path: Path) -> None:
    _memory(tmp_path)
    dialog = make()
    button = dialog.memory.sections[0].delete_buttons[0]
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Return)
    assert dialog.isVisible()
    assert dialog.memory.sections[0].entries == ["two", "two"]


def test_delete_all_asks_first_and_keeps_the_other_lines(
    make: Any, app: QApplication, tmp_path: Path
) -> None:
    path = _memory(tmp_path)
    memory = make().memory.sections[0]
    memory.delete_all.click()
    assert path.read_bytes() == FILE.encode()
    memory.keep.click()
    assert path.read_bytes() == FILE.encode() and memory.confirm is None
    memory.delete_all.click()
    memory.confirm.click()
    assert path.read_bytes() == b"# mine\r\n\r\n  - indented note\r\n-not a fact\r\nlast line"
    assert memory.entries == [] and memory.delete_all is None


def test_a_line_added_since_the_list_was_shown_survives(make: Any, tmp_path: Path) -> None:
    path = _memory(tmp_path, "- one\n")
    memory = make().memory.sections[0]
    path.write_bytes(b"- one\n- newer\n")
    memory.delete_buttons[0].click()
    assert path.read_bytes() == b"- newer\n"


def test_an_unreadable_file_is_never_written(make: Any, tmp_path: Path) -> None:
    path = tmp_path / "updraft-memory.md"
    path.write_bytes(b"- \xff\xfe\n")
    memory = make().memory.sections[0]
    assert memory.delete_all is None and memory.delete_buttons == []
    assert "could not read" in memory.status.text()
    for change in (memory.source.delete_all, lambda: memory.source.delete("- x")):
        with pytest.raises(UnicodeError):
            change()
    assert path.read_bytes() == b"- \xff\xfe\n"


def test_a_file_that_turns_unreadable_is_not_overwritten(make: Any, tmp_path: Path) -> None:
    path = _memory(tmp_path, "- one\n")
    memory = make().memory.sections[0]
    path.write_bytes(b"\xff")
    memory.delete_buttons[0].click()
    assert path.read_bytes() == b"\xff"


def test_no_file_says_how_to_start(make: Any, tmp_path: Path) -> None:
    memory = make().memory.sections[0]
    assert "remember" in memory.status.text()
    assert not memory.open.isEnabled() and memory.delete_all is None


def test_routines_are_listed_and_deleted_the_same_way(make: Any, tmp_path: Path) -> None:
    path = tmp_path / "updraft-routines.md"
    path.write_bytes(b"# mine\n- morning: open mail\n  then the calendar\n- evening: backup\n")
    routines = make().memory.sections[1]
    assert routines.isVisible() and routines.entries == [
        "morning: open mail\nthen the calendar",
        "evening: backup",
    ]
    routines.delete_buttons[0].click()
    assert path.read_bytes() == b"# mine\n- evening: backup\n"


def test_open_file_opens_that_file(make: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _memory(tmp_path)
    opened: list[QUrl] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    make().memory.sections[0].open.click()
    assert [Path(url.toLocalFile()) for url in opened] == [path]
