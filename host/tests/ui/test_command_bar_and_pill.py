from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication
from updraft_host.ui import command_bar, review_pill
from updraft_host.ui.command_bar import BarState, CommandBar
from updraft_host.ui.qa.checks import Finding
from updraft_host.ui.qa.matrix import run_matrix
from updraft_host.ui.review_pill import ReviewPill


@pytest.fixture(scope="module", autouse=True)
def _app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _errors(factory: object) -> list[Finding]:
    return [f for f in run_matrix(factory) if f.severity == "error"]  # type: ignore[arg-type]


# --- command bar ---


def test_enter_submits_trimmed_text_and_clears_the_field() -> None:
    bar = CommandBar()
    spy = QSignalSpy(bar.submitted)
    bar.input.setText("  open notepad  ")
    QTest.keyClick(bar.input, Qt.Key.Key_Return)
    assert spy.count() == 1
    assert spy.at(0) == ["open notepad"]
    assert bar.input.text() == ""


def test_enter_on_blank_text_submits_nothing() -> None:
    bar = CommandBar()
    spy = QSignalSpy(bar.submitted)
    bar.input.setText("   ")
    QTest.keyClick(bar.input, Qt.Key.Key_Return)
    assert spy.count() == 0


def test_a_single_escape_keeps_the_draft_and_does_not_stop() -> None:
    bar = CommandBar(clock=Clock())
    stop = QSignalSpy(bar.stop_requested)
    bar.input.setText("half a thought")
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    assert bar.input.text() == "half a thought"
    assert stop.count() == 0


def test_escape_twice_within_a_second_requests_stop_and_still_keeps_the_draft() -> None:
    clock = Clock()
    bar = CommandBar(clock=clock)
    stop = QSignalSpy(bar.stop_requested)
    bar.input.setText("keep me")
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    clock.now += 0.6
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    assert stop.count() == 1
    assert bar.input.text() == "keep me"


def test_two_escapes_more_than_a_second_apart_do_not_stop() -> None:
    clock = Clock()
    bar = CommandBar(clock=clock)
    stop = QSignalSpy(bar.stop_requested)
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    clock.now += 1.5
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    assert stop.count() == 0


def test_a_third_escape_needs_a_new_pair() -> None:
    clock = Clock()
    bar = CommandBar(clock=clock)
    stop = QSignalSpy(bar.stop_requested)
    for _ in range(3):
        QTest.keyClick(bar.input, Qt.Key.Key_Escape)
        clock.now += 0.2
    assert stop.count() == 1


@pytest.mark.safety
@pytest.mark.parametrize("state", list(BarState))
def test_inv3_stop_is_visible_and_enabled_in_every_state(state: BarState) -> None:
    bar = CommandBar()
    bar.show()
    bar.set_state(state)
    assert bar.stop.isVisible()
    assert bar.stop.isEnabled()
    spy = QSignalSpy(bar.stop_requested)
    bar.stop.click()
    assert spy.count() == 1


def test_offline_blocks_typing_and_every_other_state_allows_it() -> None:
    bar = CommandBar()
    for state in BarState:
        bar.set_state(state)
        assert bar.input.isEnabled() is (state is not BarState.OFFLINE)


def test_every_state_has_a_distinct_label_so_colour_is_never_the_only_signal() -> None:
    bar = CommandBar()
    labels = []
    for state in BarState:
        bar.set_state(state)
        labels.append(bar.status.text())
        assert bar.status.accessibleName() == bar.status.text()
    assert len(set(labels)) == len(BarState)


def test_mic_is_a_toggle_that_reports_both_directions() -> None:
    bar = CommandBar()
    spy = QSignalSpy(bar.mic_toggled)
    bar.mic.click()
    bar.mic.click()
    assert [spy.at(i)[0] for i in range(spy.count())] == [True, False]


def test_tab_order_reaches_input_mic_stop_and_minimize() -> None:
    bar = CommandBar()
    bar.show()
    bar.activateWindow()
    QApplication.processEvents()
    seen: list[str] = []
    for _ in range(5):
        QTest.keyClick(bar, Qt.Key.Key_Tab)
        focus = QApplication.focusWidget()
        seen.append(focus.objectName() if focus else "")
    assert {"barInput", "barMic", "barStop", "barMinimize"} <= set(seen)


# --- review pill ---


@pytest.mark.safety
def test_inv5_the_countdown_expiring_cancels_and_never_confirms() -> None:
    pill = ReviewPill("Delete 12 files", action_id="a1", seconds=3)
    confirmed, cancelled = QSignalSpy(pill.confirmed), QSignalSpy(pill.cancelled)
    for _ in range(10):
        pill.tick()
    assert confirmed.count() == 0
    assert cancelled.count() == 1
    assert cancelled.at(0) == ["a1", "timeout"]


@pytest.mark.safety
def test_inv5_cancel_has_initial_focus_so_a_stray_key_cannot_approve() -> None:
    pill = ReviewPill("Send the email", arm_delay_s=0)
    pill.show()
    pill.activateWindow()
    QApplication.processEvents()
    assert QApplication.focusWidget() is pill.cancel
    confirmed, cancelled = QSignalSpy(pill.confirmed), QSignalSpy(pill.cancelled)
    # Space is what activates a focused push button; send it to the widget that really has focus.
    focused = QApplication.focusWidget()
    assert focused is not None
    QTest.keyClick(focused, Qt.Key.Key_Space)
    assert confirmed.count() == 0
    assert cancelled.count() == 1


@pytest.mark.safety
def test_inv5_a_click_that_lands_right_after_the_pill_appears_does_not_confirm() -> None:
    clock = Clock()
    pill = ReviewPill("Send the email", action_id="a1", clock=clock)
    pill.show()
    confirmed = QSignalSpy(pill.confirmed)
    pill.confirm.click()  # 0 s after it appeared
    assert confirmed.count() == 0
    assert not pill.resolved
    clock.now += 0.31
    pill.confirm.click()
    assert confirmed.count() == 1
    assert confirmed.at(0) == ["a1"]


@pytest.mark.safety
def test_inv5_confirm_and_cancel_both_carry_the_action_id() -> None:
    first = ReviewPill("Send", action_id="send-7", arm_delay_s=0)
    second = ReviewPill("Delete", action_id="del-9", arm_delay_s=0)
    got_confirm, got_cancel = QSignalSpy(first.confirmed), QSignalSpy(second.cancelled)
    first.confirm.click()
    second.cancel.click()
    assert got_confirm.at(0) == ["send-7"]
    assert got_cancel.at(0) == ["del-9", "user"]


def test_the_pill_resolves_exactly_once() -> None:
    pill = ReviewPill("Send the email", seconds=2, arm_delay_s=0)
    confirmed, cancelled = QSignalSpy(pill.confirmed), QSignalSpy(pill.cancelled)
    pill.confirm.click()
    pill.confirm.click()
    pill.cancel.click()
    for _ in range(5):
        pill.tick()
    assert (confirmed.count(), cancelled.count()) == (1, 0)
    assert pill.resolved


def test_user_cancel_reports_its_reason_and_stops_the_countdown() -> None:
    pill = ReviewPill("Send the email", action_id="a1", seconds=3)
    cancelled = QSignalSpy(pill.cancelled)
    pill.cancel.click()
    pill.tick()
    assert cancelled.count() == 1
    assert cancelled.at(0) == ["a1", "user"]
    assert pill.remaining == 3


def test_countdown_text_and_accessible_name_follow_the_remaining_time() -> None:
    pill = ReviewPill("Send the email", seconds=5)
    assert "5" in pill.countdown.text()
    pill.tick()
    assert "4" in pill.countdown.text()
    assert pill.countdown.accessibleName() == pill.countdown.text()


# --- the whole render matrix (4 text sets x 3 themes, at this process's scale) ---


@pytest.mark.parametrize(
    "factory", [command_bar.build, review_pill.build], ids=["command_bar", "review_pill"]
)
def test_meets_every_quality_check_in_every_theme_and_text_set(factory: object) -> None:
    assert _errors(factory) == []
