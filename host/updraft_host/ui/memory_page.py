"""The Memory tab of Settings: what Updraft remembers and the saved routines, with delete and open.

The engine owns these files (``engine/updraft/memory.py``): one entry per line starting "- ", every other
line is the user's own. This page removes entry lines only and leaves every other byte as it was. A file that
cannot be read is never written. Only the user's clicks here change anything.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from updraft_host.ui import style, theme


@dataclass(frozen=True)
class MemoryStrings:
    intro: str = "Deleting takes effect at once. Cancel does not bring it back."
    memory_title: str = "What Updraft remembers"
    memory_empty: str = "Nothing saved yet. Type: remember my projects are in D:\\Work"
    routines_title: str = "Saved routines"
    routines_empty: str = "No routines saved."
    unreadable: str = "I could not read this file, so I have not changed it:\n{path}"
    not_saved: str = "I could not change the file, so nothing was deleted."
    open_failed: str = "Windows could not open the file. It is here: {path}"
    delete: str = "Delete"
    delete_name: str = "Delete: {entry}"
    delete_all: str = "Delete all"
    open_file: str = "Open file"
    ask: str = "Delete all of these? Count: {count}"
    keep: str = "Keep them"


def default_folder() -> Path:
    return Path.home() / ".updraft"


class SavedList:
    """The entries of one file: lines starting "- ". A routine (``- name: words``) also owns the lines after
    it that start with two spaces. Every method raises ``OSError`` or ``UnicodeError`` and then changes
    nothing."""

    def __init__(self, path: Path, *, continued: bool = False) -> None:
        self.path = path
        self._continued = continued

    def _lines(self) -> list[str]:
        """Each line with its own ending, so that what is kept is written back byte for byte."""
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return []
        return data.decode("utf-8").splitlines(keepends=True)

    def _spans(self, lines: list[str]) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        for start, line in enumerate(lines):
            if not line.startswith("- "):
                continue
            end = start + 1
            while self._continued and ": " in line and end < len(lines) and lines[end].startswith("  "):
                end += 1
            spans.append((start, end))
        return spans

    @staticmethod
    def _block(lines: list[str], start: int, end: int) -> str:
        return "\n".join(line.splitlines()[0] for line in lines[start:end])

    def entries(self) -> list[tuple[str, str]]:
        """(the entry as it is in the file, the text to show)."""
        lines = self._lines()
        found = [self._block(lines, *span) for span in self._spans(lines)]
        shown = [(block, block[2:].replace("\n  ", "\n").strip()) for block in found]
        return [(block, text) for block, text in shown if text]

    def delete(self, block: str) -> None:
        """Remove one entry equal to ``block``. The file is read again first: it may have changed."""
        lines = self._lines()
        for start, end in self._spans(lines):
            if self._block(lines, start, end) == block:
                del lines[start:end]
                self._write(lines)
                return

    def delete_all(self) -> None:
        lines = self._lines()
        spans = self._spans(lines)
        if spans:
            dropped = {index for start, end in spans for index in range(start, end)}
            self._write([line for index, line in enumerate(lines) if index not in dropped])

    def _write(self, lines: list[str]) -> None:
        new = self.path.with_name(self.path.name + ".new")
        new.write_bytes("".join(lines).encode("utf-8"))
        os.replace(new, self.path)  # atomic: a crash leaves the old file or the new one


_LONG_WORD = re.compile(r"\S{32,}")


def _breakable(text: str) -> str:
    """A label will not break a long path, so let it wrap anywhere inside very long words (display only)."""
    return _LONG_WORD.sub(lambda word: "\u200b".join(word.group()), text)


def _label(text: str, pixels: int, weight: QFont.Weight = QFont.Weight.Normal) -> QLabel:
    label = QLabel(_breakable(text))
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setFont(theme.font(label.font(), pixels, weight))
    return label


class Section(QWidget):
    """One file: its title, its entries in a card, and what can be done with it."""

    def __init__(
        self, source: SavedList, title: str, empty: str, strings: MemoryStrings, *, hide_if_missing: bool
    ) -> None:
        super().__init__()
        self.source = source
        self._title, self._empty, self._strings = title, empty, strings
        self._hide_if_missing = hide_if_missing
        self.delete_buttons: list[theme.PillButton] = []
        self.entries: list[str] = []

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._body: QWidget | None = None
        self.reload()

    def _button(
        self, text: str, clicked: Callable[[], None], kind: theme.Kind = theme.Kind.NEUTRAL
    ) -> theme.PillButton:
        button = theme.PillButton(text, kind=kind)
        button.setAutoDefault(True)  # Enter presses the focused button, not the dialog's Save
        button.clicked.connect(lambda _checked=False: clicked())
        return button

    def reload(self, problem: str = "") -> None:
        s = self._strings
        try:
            found = self.source.entries()
            readable = True
        except (OSError, UnicodeError):
            found, readable = [], False
        self.entries = [text for _line, text in found]
        self.delete_buttons = []
        self.status: QLabel | None = None
        self.delete_all: theme.PillButton | None = None
        self.confirm: theme.PillButton | None = None
        self.keep: theme.PillButton | None = None

        if self._body is not None:
            self._body.hide()
            self._layout.removeWidget(self._body)
            self._body.deleteLater()
        self._body = body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self._layout.addWidget(body)
        column.addWidget(_label(self._title, theme.META_PX, QFont.Weight.DemiBold))

        self.button_row = QWidget()
        actions = QHBoxLayout(self.button_row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        self.open = self._button(s.open_file, self._open)
        self.open.setEnabled(self.source.path.is_file())
        actions.addWidget(self.open)
        if found:
            self.delete_all = self._button(s.delete_all, self._ask)
            actions.addWidget(self.delete_all)
        actions.addStretch(1)
        column.addWidget(self.button_row)  # above the list, so a long one cannot scroll them away

        card = QFrame()
        card.setObjectName("card")
        rows = QVBoxLayout(card)
        rows.setContentsMargins(12, 4, 6, 4)
        rows.setSpacing(0)
        column.addWidget(card)
        if not readable:
            self.status = _label(s.unreadable.format(path=self.source.path), theme.META_PX)
            rows.setContentsMargins(12, 12, 12, 12)
            rows.addWidget(self.status)
        elif not found:
            self.status = _label(self._empty, theme.META_PX)
            self.status.setProperty("muted", "true")
            rows.setContentsMargins(12, 12, 12, 12)
            rows.addWidget(self.status)
        for index, (line, text) in enumerate(found):
            if index:
                rule = QFrame()
                rule.setObjectName("rule")
                rule.setFixedHeight(1)
                rows.addWidget(rule)
            row = QHBoxLayout()
            row.setSpacing(8)
            row.setContentsMargins(0, 2, 0, 2)
            entry = _label(text, theme.BODY_PX)
            entry.setAccessibleName(text)
            row.addWidget(entry, 1, Qt.AlignmentFlag.AlignVCenter)
            button = self._button(s.delete, partial(self._delete, line), theme.Kind.GHOST)
            button.setAccessibleName(s.delete_name.format(entry=text))
            self.delete_buttons.append(button)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            rows.addLayout(row)

        if problem:
            column.insertWidget(2, _label(problem, theme.META_PX))
        self.setVisible(not self._hide_if_missing or self.source.path.exists())

    def _ask(self) -> None:
        """Swap the buttons for a second question. The safe answer has the focus."""
        s = self._strings
        assert self._body is not None
        asking = QWidget()
        column = QVBoxLayout(asking)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(_label(s.ask.format(count=len(self.entries)), theme.META_PX))
        row = QHBoxLayout()
        row.setSpacing(4)
        self.keep = self._button(s.keep, self.reload)
        self.confirm = self._button(s.delete_all, self._delete_all, theme.Kind.DANGER)
        row.addWidget(self.keep)
        row.addWidget(self.confirm)
        row.addStretch(1)
        column.addLayout(row)
        self.button_row.hide()
        layout = self._body.layout()
        assert isinstance(layout, QVBoxLayout)
        layout.insertWidget(2, asking)  # under the title, where the button just pressed was
        self.keep.setFocus()

    def _delete(self, line: str) -> None:
        index = next((i for i, b in enumerate(self.delete_buttons) if b.hasFocus()), 0)
        self._change(lambda: self.source.delete(line))
        if self.delete_buttons:
            self.delete_buttons[min(index, len(self.delete_buttons) - 1)].setFocus()

    def _delete_all(self) -> None:
        self._change(self.source.delete_all)

    def _change(self, change: Callable[[], None]) -> None:
        try:
            change()
        except (OSError, UnicodeError):
            self.reload(self._strings.not_saved)
        else:
            self.reload()

    def _open(self) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.source.path))):
            self.reload(self._strings.open_failed.format(path=self.source.path))


class MemoryPage(QWidget):
    """Nothing is read from disk until the page is first shown."""

    def __init__(self, folder: Path | None = None, strings: MemoryStrings | None = None) -> None:
        super().__init__()
        self._folder = folder
        self._strings = strings or MemoryStrings()
        self.sections: list[Section] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        intro = QLabel(self._strings.intro)
        intro.setWordWrap(True)
        intro.setProperty("muted", "true")
        intro.setFont(theme.font(intro.font(), theme.META_PX))
        outer.addWidget(intro)

        self.area = QScrollArea()
        self.area.setObjectName("saved")
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.area.setMinimumHeight(300)
        self._content = content = QWidget()
        content.setObjectName("savedContent")
        self._column = QVBoxLayout(content)
        self._column.setContentsMargins(0, 8, 4, 0)
        self._column.setSpacing(24)
        self._column.addStretch(1)
        self.area.setWidget(content)
        content.setAutoFillBackground(False)
        outer.addWidget(self.area, 1)
        self._restyle()

    def load(self) -> None:
        """Read the files (again). Called each time the page is shown."""
        if self.sections:
            for section in self.sections:
                section.reload()
            self._widen()
            return
        folder = self._folder or default_folder()
        s = self._strings
        self.sections = [
            Section(
                SavedList(folder / "updraft-memory.md"),
                s.memory_title,
                s.memory_empty,
                s,
                hide_if_missing=False,
            ),
            Section(
                SavedList(folder / "updraft-routines.md", continued=True),
                s.routines_title,
                s.routines_empty,
                s,
                hide_if_missing=True,
            ),
        ]
        for index, section in enumerate(self.sections):
            self._column.insertWidget(index, section)
        self._widen()

    def _widen(self) -> None:
        """Long translations make the window wider rather than cutting off a button."""
        self._column.activate()
        self.area.setMinimumWidth(self._content.minimumSizeHint().width() + 16)

    def showEvent(self, event: QShowEvent) -> None:
        self.load()
        super().showEvent(event)

    def _restyle(self) -> None:
        t = theme.current()
        sheet = (
            style.stylesheet(t)
            + f"""
QScrollArea#saved, QWidget#savedContent {{ background: transparent; }}
QFrame#card {{ background: {t.field.name()}; border: 1px solid {t.border.name()};
    border-radius: {theme.BLOCK_RADIUS}px; }}
QFrame#card QFrame#rule {{ background: {t.border.name()}; }}
"""
        )
        if self.styleSheet() != sheet:
            self.setStyleSheet(sheet)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            self._restyle()
        return super().event(event)


_scratch: list[tempfile.TemporaryDirectory[str]] = []


def build(scenario: object) -> QWidget:
    """Factory for the QA matrix, on a throwaway folder: every visible string goes through scenario.t()."""
    t: Callable[[str], str] = scenario.t  # type: ignore[attr-defined]
    scratch = tempfile.TemporaryDirectory()
    _scratch.append(scratch)
    folder = Path(scratch.name)
    memory = f"# {t('notes')}\n- {t('my projects are in D:')}\n- {t('invoices go to accounts')}\n"
    (folder / "updraft-memory.md").write_text(memory, encoding="utf-8")
    (folder / "updraft-routines.md").write_text(f"- {t('morning: open mail')}\n", encoding="utf-8")
    d = MemoryStrings()
    words = {f.name: t(getattr(d, f.name)) for f in fields(d) if "{" not in getattr(d, f.name)}
    page = MemoryPage(folder, replace(d, **words))
    page.setMinimumWidth(460)
    page.load()
    page.area.setMinimumHeight(900)  # the checks look at pixels, so nothing may be scrolled out of sight
    return page
