"""Shared stylesheet for the parts of the chrome that Qt draws itself (labels and the text field).

Colours come from `updraft_host.ui.theme`: a light or dark token set chosen from the palette, or plain
palette roles in a high-contrast theme. Buttons are not styled here; `theme.PillButton` paints them,
including its focus ring. No colour literals in this file.

Widgets that call `apply` must call it again on `QEvent.ApplicationPaletteChange`, so a theme switch is live.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from updraft_host.ui import theme


def stylesheet(t: theme.Tokens) -> str:
    return f"""
QLabel {{ color: {t.text.name()}; background: transparent; }}
QLabel[muted="true"] {{ color: {t.muted.name()}; }}
QLineEdit {{
    background: {t.field.name()};
    color: {t.text.name()};
    placeholder-text-color: {t.muted.name()};
    border: 2px solid {t.field.name()};
    border-radius: 19px;
    padding: 0px 14px;
    selection-background-color: {t.ring.name()};
    selection-color: {t.surface.name()};
}}
QLineEdit:focus {{ border: 2px solid {t.ring.name()}; }}
QLineEdit:disabled {{ color: {t.muted.name()}; }}
QLineEdit#barInput {{ background: transparent; border: 2px solid transparent; padding: 0px 6px; }}
QLineEdit#barInput:focus {{ border: 2px solid transparent; }}
QTextEdit {{
    color: {t.text.name()};
    background: transparent;
    border: 2px solid transparent;
    border-radius: {theme.BLOCK_RADIUS}px;
    selection-background-color: {t.ring.name()};
    selection-color: {t.surface.name()};
}}
QTextEdit:focus {{ border: 2px solid {t.ring.name()}; }}
QTextEdit#pillAction {{ background: {t.field.name()}; border: 2px solid {t.field.name()}; padding: 8px; }}
QTextEdit#pillAction:focus {{ border: 2px solid {t.ring.name()}; }}
QTextEdit#pillReason {{ color: {t.muted.name()}; }}
QTextEdit#barAnswer {{ padding: 0px 6px; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {t.scrollbar.name()}; border-radius: 3px; }}
QScrollBar::handle:vertical {{ min-height: 24px; }}
QScrollBar::handle:horizontal {{ min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def apply(widget: QWidget) -> None:
    sheet = stylesheet(theme.current())
    if widget.styleSheet() != sheet:
        widget.setStyleSheet(sheet)


def refresh(widget: QWidget) -> None:
    """Make the style sheet engine read the sheet afresh, even if the text is unchanged. Qt keeps rules per
    widget address, and after many windows have come and gone a new one can be polished with another palette's
    rules (seen in a long test run: dark text on a dark card). Called once, when a window is first shown."""
    sheet = stylesheet(theme.current())
    widget.setStyleSheet("")
    widget.setStyleSheet(sheet)
