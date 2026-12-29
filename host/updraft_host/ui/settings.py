"""The Settings window: the NVIDIA API key and what Updraft is allowed to do.

The key is checked by running the engine's key check in a child process, because only the engine talks to a
model provider. The window never shows a key it did not just get from the user's own typing.
"""

from __future__ import annotations

import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from updraft_host import keys, launch, preferences
from updraft_host.ui import style, theme
from updraft_host.ui.memory_page import MemoryPage

KEY_PAGE = "https://build.nvidia.com/settings/api-keys"

Checker = Callable[[str], str]


def check_with_nvidia(key: str) -> str:
    """One sentence for the user about whether ``key`` works. Blocks for up to half a minute."""
    try:
        code = subprocess.run(  # noqa: S603 - fixed argv, our own program
            launch.worker("key-check"),
            env=keys.with_key(os.environ, key),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=launch.flags(),
            timeout=45,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        return "NVIDIA took too long to answer. Try again in a moment."
    except OSError:
        return "I could not run the check."
    return {
        0: "This key works.",
        10: "NVIDIA did not accept this key. Check that you copied all of it.",
        11: "I could not reach NVIDIA. Check your internet connection.",
    }.get(code, "NVIDIA answered, but not as expected. Try again in a moment.")


class SettingsDialog(QDialog):
    _checked = Signal(int, str)  # which check, what it found

    def __init__(
        self, *, hotkey: str = "", checker: Checker = check_with_nvidia, folder: Path | None = None
    ) -> None:
        super().__init__()
        self._checker = checker
        self._check_number = 0
        self.changed = False  # something was saved or removed, so Updraft has to restart
        self._before = preferences.load()
        _key, self._source = keys.current()

        self.setWindowTitle("Updraft settings")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(460)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(8)

        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.general_tab = theme.PillButton("General", kind=theme.Kind.TAB)
        self.memory_tab = theme.PillButton("Memory", kind=theme.Kind.TAB)
        for index, tab in enumerate((self.general_tab, self.memory_tab)):
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
            tab.setAutoDefault(False)
            tab.clicked.connect(lambda _checked=False, i=index: self.pages.setCurrentIndex(i))
            tabs.addWidget(tab)
        self.general_tab.setChecked(True)
        tabs.addStretch(1)
        outer.addLayout(tabs)
        outer.addSpacing(8)

        self.pages: QStackedWidget = QStackedWidget()
        outer.addWidget(self.pages)
        general = QWidget()
        self.pages.addWidget(general)
        self.memory = MemoryPage(folder)  # reads nothing until its tab is shown
        self.pages.addWidget(self.memory)
        layout = QVBoxLayout(general)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(self._heading("NVIDIA API key"))
        self.where = self._note("")
        layout.addWidget(self.where)
        self.field = QLineEdit()
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setMinimumHeight(38)
        self.field.setAccessibleName("NVIDIA API key")
        self.field.textChanged.connect(self._edited)
        layout.addWidget(self.field)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.test = theme.PillButton("Test key")
        self.test.setAutoDefault(False)
        self.test.clicked.connect(self._test)
        row.addWidget(self.test)
        self.get_key = theme.PillButton("Get a free key")
        self.get_key.setAutoDefault(False)
        self.get_key.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(KEY_PAGE)))
        row.addWidget(self.get_key)
        self.remove = theme.PillButton("Remove saved key")
        self.remove.setAutoDefault(False)
        self.remove.clicked.connect(self._remove)
        row.addWidget(self.remove)
        row.addStretch(1)
        layout.addLayout(row)

        self.result_line = self._note("")
        self.result_line.hide()
        layout.addWidget(self.result_line)

        rule = QFrame()
        rule.setObjectName("rule")
        rule.setFixedHeight(1)
        layout.addSpacing(8)
        layout.addWidget(rule)
        layout.addSpacing(8)

        layout.addWidget(self._heading("What Updraft may do"))
        self.drive = QRadioButton("Act on my computer")
        self.watch = QRadioButton("Watch only: suggest, never act")
        group = QButtonGroup(self)
        group.addButton(self.drive)
        group.addButton(self.watch)
        (self.drive if self._before.mode == "drive" else self.watch).setChecked(True)
        layout.addWidget(self.drive)
        layout.addWidget(
            self._note(
                "It runs commands, makes files, opens apps and searches the web, and asks you before risky "
                "steps. Move the mouse or press Esc twice to stop it.",
                indent=True,
            )
        )
        layout.addSpacing(4)
        layout.addWidget(self.watch)
        layout.addWidget(self._note("It tells you the next step and touches nothing.", indent=True))
        layout.addSpacing(8)
        self.read_aloud = QCheckBox("Read answers aloud")
        self.read_aloud.setChecked(self._before.read_aloud)
        layout.addWidget(self.read_aloud)
        if hotkey:
            layout.addSpacing(8)
            layout.addWidget(self._note(f"Hold {hotkey} to talk to Updraft. Tap it to type."))
        layout.addStretch(1)

        outer.addSpacing(14)
        bottom = QHBoxLayout()
        bottom.setSpacing(4)
        bottom.addStretch(1)
        self.cancel = theme.PillButton("Cancel")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        bottom.addWidget(self.cancel)
        self.save = theme.PillButton("Save", kind=theme.Kind.SOLID)
        self.save.setDefault(True)
        self.save.clicked.connect(self._save)
        bottom.addWidget(self.save)
        outer.addLayout(bottom)

        self._checked.connect(self._show_check)
        self._restyle()
        self._describe()

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setFont(theme.font(label.font(), 15, QFont.Weight.DemiBold))
        return label

    @staticmethod
    def _note(text: str, *, indent: bool = False) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setProperty("muted", "true")
        label.setFont(theme.font(label.font(), 13))
        if indent:
            label.setContentsMargins(26, 0, 0, 0)
        return label

    def _restyle(self) -> None:
        t = theme.current()
        sheet = (
            style.stylesheet(t)
            + f"""
QDialog {{ background: {t.surface.name()}; }}
QFrame#rule {{ background: {t.border.name()}; }}
QRadioButton, QCheckBox {{ color: {t.text.name()}; spacing: 8px; padding: 3px; font-size: 14px; }}
"""
        )
        if self.styleSheet() != sheet:
            self.setStyleSheet(sheet)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            self._restyle()
        return super().event(event)

    def _describe(self) -> None:
        words = {
            keys.Source.NONE: "Updraft uses NVIDIA's models. Paste your key to get going.",
            keys.Source.SAVED: "A key is saved in Windows Credential Manager. Paste a new one to replace it.",
            keys.Source.ENVIRONMENT: "Using the key from your NVIDIA_API_KEY environment variable. "
            "Paste a key here to use that one instead.",
        }
        self.where.setText(words[self._source])
        self.field.setPlaceholderText("nvapi-..." if self._source is keys.Source.NONE else "Paste a new key")
        self.remove.setVisible(self._source is keys.Source.SAVED)
        self.test.setEnabled(bool(self._key_to_use()))

    def _key_to_use(self) -> str:
        return self.field.text().strip() or keys.current()[0]

    def _say(self, text: str) -> None:
        self.result_line.setText(text)
        self.result_line.setVisible(bool(text))
        self.adjustSize()
        self._fit()

    def _fit(self) -> None:
        """Qt caps a first size at two thirds of the screen, which clips wrapped text on a small one."""
        layout = self.layout()
        assert layout is not None
        needed = layout.totalHeightForWidth(self.width())
        if needed > self.height():
            self.resize(self.width(), needed)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit()

    def _edited(self) -> None:
        self._check_number += 1  # an answer about the previous text no longer applies
        self.test.setEnabled(bool(self._key_to_use()))
        self._say("")

    def _test(self) -> None:
        key = self._key_to_use()
        if not keys.usable(key):
            self._say("That does not look like an API key. Check that you copied all of it.")
            return
        self._check_number += 1
        number = self._check_number
        self.test.setEnabled(False)
        self._say("Checking with NVIDIA...")

        def work() -> None:
            self._checked.emit(number, self._checker(key))

        threading.Thread(target=work, daemon=True).start()

    def _show_check(self, number: int, text: str) -> None:
        self.test.setEnabled(bool(self._key_to_use()))
        if number == self._check_number:
            self._say(text)

    def _remove(self) -> None:
        try:
            keys.forget()
        except keys.KeyStoreError as exc:
            self._say(str(exc))
            return
        self.changed = True
        _key, self._source = keys.current()
        self._describe()
        self._say("The saved key was removed.")

    def _save(self) -> None:
        typed = self.field.text().strip()
        if not typed and self._source is keys.Source.NONE:
            self._say("Paste your API key first.")
            self.field.setFocus()
            return
        chosen = preferences.Preferences(
            mode="drive" if self.drive.isChecked() else "watch", read_aloud=self.read_aloud.isChecked()
        )
        try:
            if typed:
                keys.save(typed)
                self.changed = True
            if chosen != self._before:
                preferences.save(chosen)
                if chosen.mode != self._before.mode:  # read_aloud is read each time: no restart
                    self.changed = True
        except (keys.KeyStoreError, OSError) as exc:
            self._say(str(exc) if isinstance(exc, keys.KeyStoreError) else "I could not save the settings.")
            return
        self.field.clear()
        self.accept()

    def done(self, result: int) -> None:
        self.field.clear()  # do not keep a pasted key around in a hidden window
        super().done(result)
