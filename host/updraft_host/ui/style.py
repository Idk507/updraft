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
"""


def apply(widget: QWidget) -> None:
    sheet = stylesheet(theme.current())
    if widget.styleSheet() != sheet:
        widget.setStyleSheet(sheet)
