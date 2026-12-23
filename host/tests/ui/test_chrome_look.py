"""The restyled chrome: the agent-output line, the opaque area under Stop, and theme tokens."""

from __future__ import annotations

import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication
from updraft_host.ui import theme
from updraft_host.ui.command_bar import BarState, CommandBar
from updraft_host.ui.qa.checks import contrast_ratio, text_contrast, window_pixels
from updraft_host.ui.qa.matrix import ensure_fonts, make_palette
from updraft_host.ui.review_pill import ReviewPill


@pytest.fixture(autouse=True)
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[QApplication]:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    ensure_fonts()
    monkeypatch.setattr(theme, "system_high_contrast", lambda: False)  # not the test machine's setting
    palette, direction = instance.palette(), instance.layoutDirection()
    instance.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    instance.setPalette(make_palette("light"))
    yield instance
    instance.setPalette(palette)
    instance.setLayoutDirection(direction)


@pytest.fixture
def bar(app: QApplication) -> Iterator[CommandBar]:
    widget = CommandBar()
    widget.show()
    widget.adjustSize()
    app.processEvents()
    yield widget
    widget.close()


# --- the agent-output line ---


def test_the_message_line_shows_nothing_until_there_is_a_message(bar: CommandBar) -> None:
    assert bar.message.text() == ""
    bar.set_message("Clicking Save")
    assert bar.message.text() == "Clicking Save"
    bar.set_message("")
    assert bar.message.text() == ""
    assert bar.message.accessibleDescription() == ""


def test_output_beyond_three_lines_is_elided_and_kept_whole_for_screen_readers(
    bar: CommandBar, app: QApplication
) -> None:
    full = "Error: the file could not be saved because " + "the folder is read only and " * 20 + "that is all"
    bar.set_message(full)
    app.processEvents()
    shown = bar.message.text()
    assert shown != full
    assert shown.endswith(chr(0x2026))
    lines = shown.split("\n")
    assert len(lines) == 3
    assert all(bar.message.fontMetrics().horizontalAdvance(line) <= bar.message.width() for line in lines)
    assert bar.message.accessibleDescription() == full
    assert bar.message.toolTip() == ""


def test_output_is_one_line_even_if_the_agent_sends_several(bar: CommandBar) -> None:
    bar.set_message("Done:\ntyped\r\nthe note")
    assert bar.message.accessibleDescription() == "Done: typed the note"


def test_output_is_never_rendered_as_markup(bar: CommandBar) -> None:
    bar.set_message("<b>Stop</b> <img src=x>")
    assert bar.message.textFormat() is Qt.TextFormat.PlainText


@pytest.mark.safety
@pytest.mark.parametrize(
    "text",
    [
        "",
        "Clicking Save",
        "x" * 4000,
        "word " * 500,
        "日本語の設定を開く",
        "إرسال الرسالة",
        "a\nb\nc\nd",
        "🙂" * 50,
    ],
)
def test_inv3_no_message_resizes_the_bar_or_moves_stop(bar: CommandBar, app: QApplication, text: str) -> None:
    before = (bar.size(), bar.minimumSizeHint(), bar.sizeHint(), bar.stop.geometry())
    bar.set_message(text)
    app.processEvents()
    bar.layout().activate()
    assert (bar.size(), bar.minimumSizeHint(), bar.sizeHint(), bar.stop.geometry()) == before


@pytest.mark.safety
@pytest.mark.parametrize("state", list(BarState))
def test_inv3_no_state_change_moves_stop(bar: CommandBar, app: QApplication, state: BarState) -> None:
    before = (bar.size(), bar.stop.geometry())
    bar.set_state(state)
    app.processEvents()
    assert (bar.size(), bar.stop.geometry()) == before


# --- what the host's Stop check relies on ---


@pytest.mark.safety
@pytest.mark.parametrize("theme_name", ["light", "dark", "high_contrast"])
@pytest.mark.parametrize("direction", [Qt.LayoutDirection.LeftToRight, Qt.LayoutDirection.RightToLeft])
def test_inv3_every_pixel_under_stop_is_opaque_and_inside_the_bar(
    app: QApplication, theme_name: str, direction: Qt.LayoutDirection
) -> None:
    app.setPalette(make_palette(theme_name))
    app.setLayoutDirection(direction)
    bar = CommandBar()
    bar.show()
    bar.adjustSize()
    app.processEvents()
    assert bar.stop.parentWidget() is bar
    box = bar.stop.geometry()
    assert bar.rect().contains(box)
    image = bar.grab().toImage()
    dpr = image.devicePixelRatio()
    see_through = [
        (x, y)
        for x in range(round(box.left() * dpr), round((box.right() + 1) * dpr))
        for y in range(round(box.top() * dpr), round((box.bottom() + 1) * dpr))
        if image.pixelColor(x, y).alpha() != 255
    ]
    assert see_through == []
    bar.close()


@pytest.mark.parametrize("factory", [CommandBar, lambda: ReviewPill("Send the email")], ids=["bar", "pill"])
def test_the_corners_are_transparent_and_the_card_fills_the_window(
    app: QApplication, factory: object
) -> None:
    widget = factory()  # type: ignore[operator]
    widget.show()
    widget.adjustSize()
    app.processEvents()
    image = widget.grab().toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(image.width() // 2, 2).alpha() == 255  # no shadow margin above the card
    assert image.pixelColor(2, image.height() // 2).alpha() == 255  # nor beside it
    widget.close()


# --- theme tokens ---


def test_the_token_set_follows_the_lightness_of_the_palette() -> None:
    assert theme.tokens_for(make_palette("light")) is theme.LIGHT
    assert theme.tokens_for(make_palette("dark")) is theme.DARK


def test_a_high_contrast_palette_gets_its_own_colours() -> None:
    palette = make_palette("high_contrast")
    t = theme.tokens_for(palette)
    assert t.surface == palette.color(QPalette.ColorRole.Window)
    assert t.text == t.muted == palette.color(QPalette.ColorRole.WindowText)
    assert t.solid == palette.color(QPalette.ColorRole.Highlight)


def test_the_system_high_contrast_setting_wins_over_lightness(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(theme, "system_high_contrast", lambda: True)
    palette = make_palette("light")
    assert theme.tokens_for(palette).surface == palette.color(QPalette.ColorRole.Window)


@pytest.mark.parametrize("t", [theme.LIGHT, theme.DARK], ids=["light", "dark"])
def test_every_text_pair_meets_wcag_aa(t: theme.Tokens) -> None:
    pairs = [
        (t.text, t.surface),
        (t.muted, t.surface),
        (t.muted, t.field),
        (t.text, t.control),
        (t.text, t.control_hover),
        (t.solid_text, t.solid),
        (t.solid_text, t.solid_hover),
    ]
    for ink, ground in pairs:
        ratio = contrast_ratio(
            (ink.red(), ink.green(), ink.blue()), (ground.red(), ground.green(), ground.blue())
        )
        assert ratio >= 4.5, (ink.name(), ground.name(), ratio)


def test_an_open_bar_follows_a_live_theme_switch(bar: CommandBar, app: QApplication) -> None:
    assert theme.LIGHT.field.name() in bar.styleSheet()
    app.setPalette(make_palette("dark"))
    app.processEvents()
    assert theme.DARK.field.name() in bar.styleSheet()
    pixels, dpr = window_pixels(bar)
    s = theme.DARK.surface
    assert tuple(pixels[round(3 * dpr), pixels.shape[1] // 2]) == (s.red(), s.green(), s.blue())


@pytest.mark.parametrize("theme_name", ["light", "dark", "high_contrast"])
def test_the_stop_label_is_really_drawn_with_strong_contrast(app: QApplication, theme_name: str) -> None:
    app.setPalette(make_palette(theme_name))
    bar = CommandBar()
    bar.show()
    bar.adjustSize()
    app.processEvents()
    pixels, dpr = window_pixels(bar)
    box = bar.stop.geometry().adjusted(14, 10, -14, -10)
    ratio = text_contrast(
        pixels[
            round(box.top() * dpr) : round(box.bottom() * dpr),
            round(box.left() * dpr) : round(box.right() * dpr),
        ]
    )
    assert ratio is not None
    assert ratio >= 7
    bar.close()


# --- review pill ---


def test_the_action_text_is_never_rendered_as_markup() -> None:
    pill = ReviewPill("<b>Do nothing</b>")
    assert pill.action.textFormat() is Qt.TextFormat.PlainText
    assert pill.action.text() == "<b>Do nothing</b>"
