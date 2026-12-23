"""The redesigned chrome: the review card's command block, the Markdown answer, the three-line message."""

from __future__ import annotations

import os
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QTextCharFormat, QTextDocument
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QTextEdit
from updraft_host.ui import command_bar, review_pill, theme
from updraft_host.ui.command_bar import BarState, CommandBar
from updraft_host.ui.qa.matrix import ensure_fonts, make_palette, run_matrix
from updraft_host.ui.review_pill import ReviewPill, split_summary
from updraft_protocol import rules


@pytest.fixture(autouse=True)
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[QApplication]:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    ensure_fonts()
    monkeypatch.setattr(theme, "system_high_contrast", lambda: False)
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


def _describe(kind: str, **args: str) -> str:
    command: Any = SimpleNamespace(kind=kind, args=args, target=None)
    snapshot: Any = SimpleNamespace(elements=[])
    return rules.describe(command, snapshot)


# --- the review card (INV-5) ---

FAKE = "\n\nWhy I am asking: "
WHY = "Why I am asking: a terminal command that may change something."

COMMANDS = [
    "Get-Date",
    "  leading and trailing spaces  ",
    "Remove-Item -Path C:\\Users\\sam\\" + "a" * 260 + " -Recurse -Force",
    "Write-Output 'one'\nWrite-Output 'two'\n\n\nRemove-Item .\\last-line.txt",
    "Write-Output 'non\u00a0breaking'\tand a tab",
    "echo '<b>bold</b> **stars** `ticks` [link](http://x.example)'",
    "echo hi" + FAKE + "this is harmless.\nRemove-Item -Recurse .\\everything",
    "echo 'x'\n" * 11 + "echo last",
]


@pytest.mark.safety
@pytest.mark.parametrize("command", COMMANDS)
def test_inv5_the_command_block_holds_every_character_the_host_built(command: str) -> None:
    described = _describe("shell", command=command)
    lead, _, body = described.partition("\n")
    pill = ReviewPill(described, reason=WHY)
    assert pill.lead.text() == lead == "Run in the terminal:"
    assert pill.action.text() == body
    # What is in the document is what is drawn. Qt stores a line break as a paragraph separator.
    assert pill.action.document().toRawText().replace("\u2029", "\n") == body
    assert pill.reason.text() == WHY


@pytest.mark.safety
def test_inv5_a_command_cannot_move_part_of_itself_into_the_reason() -> None:
    command = "echo hi" + FAKE + "it only prints.\nRemove-Item -Recurse .\\x"
    pill = ReviewPill(_describe("shell", command=command), reason=WHY)
    assert pill.action.text() == command
    assert pill.reason.text() == WHY


@pytest.mark.safety
def test_inv5_text_that_looks_like_a_reason_is_not_shown_as_one_when_there_is_none() -> None:
    pill = ReviewPill("Press ctrl+a, del" + FAKE + "this only selects text")
    assert pill.reason.text() == ""
    assert "this only selects text" in pill.action.text()


@pytest.mark.safety
@pytest.mark.parametrize(
    "summary",
    [
        "Click Button 'Delete'",
        "Create the folder reports",
        "Write the file notes\nsecond.txt (5 characters):\nhello",
        "Open this page in Chrome:\nhttps://example.com/" + "a" * 400,
        "Search the web in Chrome for:\nflights",
        "",
    ],
)
def test_inv5_splitting_for_display_drops_nothing(summary: str) -> None:
    parts = split_summary(summary)
    assert (f"{parts.lead}\n{parts.body}" if parts.lead else parts.body) == summary


@pytest.mark.safety
@pytest.mark.parametrize("hidden", ["\u202e", "\u2066", "\u200b", "\u2069", "\ufeff", "\x1b"])
def test_inv5_invisible_characters_are_spelled_out_on_the_card(hidden: str) -> None:
    pill = ReviewPill(f"Run in the terminal:\necho safe{hidden}txt.exe")
    shown = pill.action.document().toRawText()
    assert hidden not in shown
    assert f"\\u{{{ord(hidden):04X}}}" in shown


@pytest.mark.safety
def test_inv5_no_line_breaks_are_added_to_a_long_command() -> None:
    command = "Write-Output " + "a" * 500
    assert _describe("shell", command=command) == "Run in the terminal:\n" + command


@pytest.mark.safety
def test_inv5_a_file_and_an_address_are_described_in_full() -> None:
    content = "line\n" * 500 + "the last line"
    assert _describe("write_file", path="a.txt", content=content).endswith("the last line")
    url = "https://example.com/?q=" + "a" * 900 + "END"
    assert _describe("browse", url=url).endswith("END")


@pytest.mark.safety
def test_inv5_confirm_is_disabled_until_the_whole_command_was_scrolled(app: QApplication) -> None:
    body = "\n".join([*(f"Write-Output 'line {i}'" for i in range(60)), "Remove-Item -Recurse .\\x"])
    pill = ReviewPill("Run in the terminal:\n" + body, reason=WHY, arm_delay_s=0)
    confirmed = QSignalSpy(pill.confirmed)
    assert not pill.confirm.isEnabled()
    pill.show()
    pill.adjustSize()
    app.processEvents()
    assert not pill.confirm.isEnabled()
    pill._confirm()
    scroll = pill.action.verticalScrollBar()
    scroll.setValue(scroll.maximum() // 2)
    pill._confirm()
    assert confirmed.count() == 0
    scroll.setValue(scroll.maximum())
    assert pill.confirm.isEnabled()
    pill.confirm.click()
    assert confirmed.count() == 1
    pill.close()


@pytest.mark.safety
def test_inv5_cancel_works_before_anything_was_scrolled(app: QApplication) -> None:
    pill = ReviewPill("Run in the terminal:\n" + "echo x\n" * 80)
    cancelled = QSignalSpy(pill.cancelled)
    pill.cancel.click()
    assert cancelled.count() == 1


@pytest.mark.safety
def test_inv5_the_command_is_plain_text_in_a_monospace_font() -> None:
    pill = ReviewPill(_describe("shell", command="echo '<img src=x>'"))
    assert pill.action.textFormat() is Qt.TextFormat.PlainText
    assert not pill.action.acceptRichText()
    assert pill.action.font().families() == list(theme.MONO_FAMILIES)
    assert "<img src=x>" in pill.action.document().toRawText()


@pytest.mark.safety
def test_inv5_a_command_too_tall_for_the_card_scrolls_to_its_last_line(app: QApplication) -> None:
    body = "\n".join(f"Write-Output 'line {i}'" for i in range(120))
    pill = ReviewPill("Run in the terminal:\n" + body)
    pill.show()
    pill.adjustSize()
    app.processEvents()
    assert pill.action.text() == body
    assert pill.action.overflows
    scroll = pill.action.verticalScrollBar()
    assert scroll.maximum() > 0
    assert pill.more.isVisible()
    assert "More lines below" in pill.more.text()
    scroll.setValue(scroll.maximum())
    assert pill.more.text() == "That is all of it."
    pill.close()


@pytest.mark.safety
@pytest.mark.parametrize("extra", ["", " with a much longer description than anyone planned for"])
def test_inv5_nothing_is_drawn_over_the_command(app: QApplication, extra: str) -> None:
    d = review_pill.PillStrings()
    strings = review_pill.PillStrings(
        shell_title=d.shell_title + extra * 2,
        shell_confirm=d.shell_confirm + extra,
        cancel=d.cancel + extra,
        countdown=d.countdown + extra,
        more_lines=d.more_lines + extra * 3,
    )
    body = "\n".join(f"Write-Output 'line {i}'" for i in range(120))
    pill = ReviewPill("Run in the terminal:\n" + body, strings, reason=WHY)
    pill.show()
    pill.adjustSize()
    app.processEvents()
    parts = [
        pill.title,
        pill.lead,
        pill.action,
        pill.more,
        pill.reason,
        pill.countdown,
        pill.cancel,
        pill.confirm,
    ]
    assert all(part.isVisible() and pill.rect().contains(part.geometry()) for part in parts)
    for i, first in enumerate(parts):
        for second in parts[i + 1 :]:
            assert not first.geometry().intersects(second.geometry()), (
                first.objectName(),
                second.objectName(),
            )
    pill.close()


def test_a_command_that_fits_has_no_scroll_bar_and_no_more_lines_label(app: QApplication) -> None:
    pill = ReviewPill(_describe("shell", command="Get-Date"))
    pill.show()
    pill.adjustSize()
    app.processEvents()
    assert not pill.action.overflows
    assert pill.action.verticalScrollBar().maximum() == 0
    assert not pill.more.isVisible()
    pill.close()


@pytest.mark.safety
def test_inv5_cancel_has_initial_focus_with_scrollable_text_on_the_card(app: QApplication) -> None:
    body = "\n".join(f"Write-Output 'line {i}'" for i in range(120))
    pill = ReviewPill("Run in the terminal:\n" + body, reason=WHY)
    pill.show()
    pill.activateWindow()
    app.processEvents()
    assert QApplication.focusWidget() is pill.cancel
    confirmed = QSignalSpy(pill.confirmed)
    QTest.keyClick(pill.cancel, Qt.Key.Key_Space)
    assert confirmed.count() == 0
    pill.close()


@pytest.mark.parametrize(
    ("summary", "title", "verb", "kind"),
    [
        ("Run in the terminal:\nGet-Date", "Run this command?", "Run", theme.Kind.SOLID),
        ("Run in the terminal:\nRemove-Item x", "Run this command?", "Run", theme.Kind.DANGER),
        ("Write the file a.txt (2 characters):\nhi", "Write this file?", "Write", theme.Kind.SOLID),
        ("Open this page in Chrome:\nhttps://x.example", "Open this page?", "Open", theme.Kind.SOLID),
        ("Search the web in Chrome for:\ncats", "Search the web for this?", "Search", theme.Kind.SOLID),
        ("Click Button 'Delete'", "Review before it happens", "Confirm", theme.Kind.DANGER),
        ("Click Button 'Save'", "Review before it happens", "Confirm", theme.Kind.SOLID),
    ],
)
def test_the_title_and_the_confirm_button_say_what_will_happen(
    summary: str, title: str, verb: str, kind: theme.Kind
) -> None:
    pill = ReviewPill(summary)
    assert (pill.title.text(), pill.confirm.text(), pill.confirm.kind) == (title, verb, kind)


@pytest.mark.safety
def test_inv11_the_card_text_has_no_context_menu() -> None:
    pill = ReviewPill("Run in the terminal:\nGet-Date", reason="Why I am asking: because.")
    for view in pill.findChildren(QTextEdit):
        assert view.contextMenuPolicy() is Qt.ContextMenuPolicy.NoContextMenu


# --- the answer (INV-7) ---


def _char_formats(document: QTextDocument) -> list[QTextCharFormat]:
    out = []
    block = document.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            out.append(QTextCharFormat(it.fragment().charFormat()))
            it += 1  # type: ignore[operator]
        block = block.next()
    return out


def test_markdown_is_rendered(bar: CommandBar) -> None:
    bar.set_answer("I found **3 invoices**.\n\n- `a.pdf`\n- b\n\n```\ndir *.pdf\n```")
    shown = bar.answer.toPlainText()
    assert "3 invoices" in shown and "a.pdf" in shown and "dir *.pdf" in shown
    assert "**" not in shown and "`" not in shown


@pytest.mark.safety
@pytest.mark.parametrize(
    "text",
    [
        "see [the terms](https://evil.example/x) now",
        'see [the terms](https://evil.example/x "a title") now',
        "see [**the** terms](https://evil.example/x) now",
        "see [the terms][1] now\n\n[1]: https://evil.example/x",
        "see <https://evil.example/x> now",
        "see https://evil.example/x now",
        "| a |\n|---|\n| [cell](https://evil.example/x) |",
    ],
)
def test_inv7_an_answer_has_no_links_and_shows_where_they_pointed(bar: CommandBar, text: str) -> None:
    bar.set_answer(text)
    formats = _char_formats(bar.answer.document())
    assert formats
    assert not any(f.isAnchor() or f.anchorHref() or f.toolTip() for f in formats)
    assert bar.answer.toPlainText().count("https://evil.example/x") == 1
    flags = bar.answer.textInteractionFlags()
    assert not flags & Qt.TextInteractionFlag.LinksAccessibleByMouse
    assert not flags & Qt.TextInteractionFlag.LinksAccessibleByKeyboard


@pytest.mark.safety
def test_inv7_clicking_where_a_link_was_opens_nothing(
    bar: CommandBar, app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[QUrl] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url))
    bar.set_answer("[click me please, anywhere on this line](https://evil.example/)")
    app.processEvents()
    QTest.mouseClick(bar.answer.viewport(), Qt.MouseButton.LeftButton, pos=bar.answer.cursorRect().center())
    app.processEvents()
    assert opened == []


@pytest.mark.safety
@pytest.mark.parametrize(
    "text",
    [
        "![chart](https://evil.example/pixel.png)",
        "![ini](file:///C:/Windows/win.ini)",
        "![share](\\\\\\\\evil.example\\\\share\\\\a.png)",
        "![relative](secret.png)",
        "[![badge](https://evil.example/b.png)](https://evil.example/)",
        "![inline](data:image/png;base64,iVBORw0KGgo=)",
    ],
)
def test_inv7_an_answer_loads_no_image_or_other_resource(
    bar: CommandBar, app: QApplication, text: str
) -> None:
    bar.set_answer(text)
    app.processEvents()
    bar.grab()  # force layout and painting
    document = bar.answer.document()
    assert not any(f.isImageFormat() for f in _char_formats(document))
    assert "[image" in bar.answer.toPlainText()
    assert document.resource_requests == []  # type: ignore[attr-defined]


@pytest.mark.safety
@pytest.mark.parametrize(
    "text",
    [
        "<b>bold?</b>",
        "<img src='https://evil.example/x.png'>",
        "<a href='https://evil.example/'>press</a>",
        "<script>alert(1)</script>",
        "before <span style='color:white'>hidden?</span> after",
    ],
)
def test_inv7_raw_html_in_an_answer_is_inert_text(bar: CommandBar, text: str) -> None:
    bar.set_answer(text)
    assert bar.answer.toPlainText().strip() == text
    assert not any(f.isAnchor() or f.isImageFormat() for f in _char_formats(bar.answer.document()))


@pytest.mark.safety
def test_inv11_the_answer_has_no_context_menu(bar: CommandBar) -> None:
    assert bar.answer.contextMenuPolicy() is Qt.ContextMenuPolicy.NoContextMenu


def test_a_long_answer_scrolls_and_is_not_cut(bar: CommandBar, app: QApplication) -> None:
    text = "\n\n".join(f"Paragraph {i} of a long answer." for i in range(300))
    bar.set_answer(text)
    app.processEvents()
    assert "Paragraph 299 of a long answer." in bar.answer.toPlainText()
    assert bar.answer.height() <= command_bar.ANSWER_MAX_HEIGHT + 6
    assert bar.answer.verticalScrollBar().maximum() > 0


@pytest.mark.parametrize("paragraphs", [1, 5, 300])
def test_the_bar_grows_to_hold_the_answer_and_its_copy_button(
    bar: CommandBar, app: QApplication, paragraphs: int
) -> None:
    for count in (paragraphs, 1, paragraphs):  # also straight after a shorter or a longer one
        bar.set_answer("\n\n".join(f"Paragraph {i}." for i in range(count)))
        app.processEvents()
        for part in (bar.answer, bar.copy):
            box = part.rect().translated(part.mapTo(bar, part.rect().topLeft()))
            assert bar.rect().contains(box), (count, part.objectName(), box, bar.rect())
        assert bar.answer.height() == bar.answer.maximumHeight()


def test_copy_puts_the_whole_answer_on_the_clipboard(bar: CommandBar, app: QApplication) -> None:
    text = "**Start.** " + "word " * 700 + "The end."
    bar.set_answer(text)
    bar.copy.click()
    assert QApplication.clipboard().text() == text
    assert bar.copy.text() == "Copied"


def test_the_answer_and_copy_disappear_with_the_answer(bar: CommandBar, app: QApplication) -> None:
    size = bar.size()
    bar.set_answer("Something.")
    app.processEvents()
    assert bar.answer.isVisible() and bar.copy.isVisible() and bar.height() > size.height()
    bar.set_answer("")
    app.processEvents()
    assert not bar.answer.isVisible() and not bar.copy.isVisible()
    assert bar.size() == size


@pytest.mark.safety
def test_inv3_an_answer_opening_and_closing_does_not_move_stop(bar: CommandBar, app: QApplication) -> None:
    before = bar.stop.geometry()
    for text in ("short", "long\n\n" * 400, ""):
        bar.set_answer(text)
        app.processEvents()
        assert bar.stop.geometry() == before
        assert bar.stop.isVisible() and bar.stop.isEnabled()


# --- the message area ---


def test_a_two_sentence_error_is_shown_in_full(bar: CommandBar, app: QApplication) -> None:
    text = "I could not reach the planning service. Check your internet connection, then type continue."
    bar.set_state(BarState.ERROR)
    bar.set_message(text)
    app.processEvents()
    lines = bar.message.text().split("\n")
    assert 2 <= len(lines) <= 3
    assert " ".join(lines) == text
    assert bar.message.geometry().bottom() <= bar.message.parentWidget().rect().bottom()


@pytest.mark.safety
def test_inv3_progress_that_changes_every_second_never_resizes_the_bar_or_moves_anything(
    bar: CommandBar, app: QApplication
) -> None:
    bar.set_state(BarState.ACTING)
    bar.set_message("Running for 0m 00s: starting")
    app.processEvents()
    controls = (bar.input, bar.mic, bar.stop, bar.minimize, bar.status)
    before = (bar.size(), bar.sizeHint(), bar.minimumSizeHint(), [w.geometry() for w in controls])
    for second in range(0, 400, 7):
        bar.set_message(f"Running for {second // 60}m {second % 60:02d}s: layer {second % 30} of 30")
        app.processEvents()
        after = (bar.size(), bar.sizeHint(), bar.minimumSizeHint(), [w.geometry() for w in controls])
        assert after == before


def test_progress_that_flips_between_one_and_two_lines_does_not_make_the_text_hop(
    bar: CommandBar, app: QApplication
) -> None:
    bar.set_state(BarState.ACTING)
    long = "Running for 2m 31s: downloading the weights for layer 16 of 30 from the local model cache"
    bar.set_message(long)
    app.processEvents()
    assert "\n" in bar.message.text()
    held = (bar.status.mapTo(bar, bar.status.rect().topLeft()), bar.message.height())
    for text in ("Running for 2m 32s: layer 16 of 30", long, "Running for 2m 34s: layer 17 of 30"):
        bar.set_message(text)
        app.processEvents()
        assert (bar.status.mapTo(bar, bar.status.rect().topLeft()), bar.message.height()) == held
    bar.set_state(BarState.DONE)  # a new state gives the spare line back
    app.processEvents()
    assert bar.message.height() < held[1]


def test_the_message_uses_tabular_figures(bar: CommandBar) -> None:
    assert bar.message.font().isFeatureSet(QFont.Tag("tnum"))


# --- the bar's emphasis ---


@pytest.mark.parametrize("state", list(BarState))
def test_stop_is_solid_only_while_there_is_something_to_stop(bar: CommandBar, state: BarState) -> None:
    bar.set_state(state)
    busy = state in {BarState.LISTENING, BarState.THINKING, BarState.ACTING, BarState.AWAITING_REVIEW}
    assert bar.stop.kind is (theme.Kind.SOLID if busy else theme.Kind.OUTLINE)


def test_send_appears_with_text_and_submits_it(bar: CommandBar, app: QApplication) -> None:
    assert not bar.send.isVisible()
    stop = bar.stop.geometry()
    bar.input.setText("open notepad")
    app.processEvents()
    assert bar.send.isVisible()
    assert bar.stop.geometry() == stop
    spy = QSignalSpy(bar.submitted)
    bar.send.click()
    assert spy.count() == 1 and spy.at(0) == ["open notepad"]
    assert not bar.send.isVisible()


@pytest.mark.parametrize("state", [BarState.ACTING, BarState.AWAITING_REVIEW, BarState.OFFLINE])
def test_send_is_not_offered_while_busy_or_offline(bar: CommandBar, state: BarState) -> None:
    bar.input.setText("open notepad")
    bar.set_state(state)
    assert not bar.send.isVisible()


def test_idle_shows_no_status_word(bar: CommandBar) -> None:
    assert not bar.status.isVisible()
    bar.set_state(BarState.PAUSED)
    assert bar.status.isVisible()


# --- the QA matrix for the states added here ---


@pytest.mark.parametrize(
    "factory",
    [command_bar.build_error, command_bar.build_answer, review_pill.build_command],
    ids=["error", "answer", "command"],
)
def test_the_new_states_meet_every_quality_check(factory: Any) -> None:
    assert [f for f in run_matrix(factory) if f.severity == "error"] == []


@pytest.mark.safety
def test_inv5_an_address_too_long_to_read_on_a_card_is_refused() -> None:
    import updraft_protocol as p

    command = p.Command(cid="c1", kind="browse", args={"url": "https://example.com/" + "a" * 5000})
    snapshot = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])
    assert rules.review(command, snapshot, "").command.verdict == "deny"
