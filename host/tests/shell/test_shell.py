"""The overlay shell: the command bar and the review pill built through the overlay guard, on a fake Win32
window world (per-handle styles and capture affinity). Real windows are covered by the selftest tests in
tests/overlay. Test names carry the invariant they protect."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from conftest import World
from PySide6.QtWidgets import QApplication
from updraft_host.input.gate import DispatchGate, DispatchRefused
from updraft_host.overlay import winapi
from updraft_host.shell import Activity, OverlayShell, ShellError


@dataclass
class Host:
    """Stands in for the host process: records what the shell tells it."""

    blocked: list[str] = field(default_factory=list)
    pause_calls: int = 0
    pause_result: bool = True
    confirmed: list[str] = field(default_factory=list)
    cancelled: list[tuple[str, str]] = field(default_factory=list)
    stops: int = 0
    activity_at_pause: Activity | None = None
    shell: OverlayShell | None = None

    def set_pause(self) -> bool:
        self.pause_calls += 1
        if self.shell is not None:
            self.activity_at_pause = self.shell.activity
        return self.pause_result


@pytest.fixture
def host() -> Host:
    return Host()


@pytest.fixture
def shell(app: QApplication, world: World, host: Host) -> Iterator[OverlayShell]:
    s = OverlayShell(app, on_blocked=host.blocked.append, set_pause=host.set_pause)
    host.shell = s
    s.review_confirmed.connect(host.confirmed.append)
    s.review_cancelled.connect(lambda action_id, reason: host.cancelled.append((action_id, reason)))
    s.stop_requested.connect(lambda: setattr(host, "stops", host.stops + 1))
    yield s
    s.close()
    app.processEvents()


def state(shell: OverlayShell) -> Activity:
    """The shell's activity, read through a function so type checking does not narrow it across calls."""
    return shell.activity


def _open_pill(shell: OverlayShell, action_id: str = "a1", seconds: int = 5) -> None:
    shell.start_session()
    shell.request_review("Send the email to Priya", action_id, seconds)


def _confirm_now(shell: OverlayShell) -> None:
    assert shell._pill is not None
    shell._pill._arm_delay_s = 0.0  # skip the stray-click guard so the test can press Confirm
    shell._pill.confirm.click()


# ---- the bar -------------------------------------------------------------------------------------------


def test_inv11_bar_is_built_through_attach_and_verified(shell: OverlayShell, world: World) -> None:
    style = world.style_of(shell.bar)
    assert style & winapi.WS_EX_NOACTIVATE and style & winapi.WS_EX_TOPMOST
    assert not style & winapi.WS_EX_TRANSPARENT  # Stop must stay clickable
    assert world.affinity[world.handle(shell.bar)] == winapi.WDA_EXCLUDEFROMCAPTURE


def test_inv11_no_shell_without_a_safe_bar(
    app: QApplication, world: World, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.exclude_fails = True
    with pytest.raises(winapi.OverlayError):
        OverlayShell(app, on_blocked=host.blocked.append)


def test_inv3_session_starts_only_with_a_visible_stop_button(shell: OverlayShell) -> None:
    with pytest.raises(ShellError, match="Stop button is not reachable"):
        shell.start_session()  # the bar was never shown
    shell.show_bar()
    shell.start_session()
    assert shell.activity is Activity.RUNNING


def test_inv3_a_bar_that_cannot_be_repaired_blocks_the_session_and_pauses(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    world.break_exclusion(shell.bar)
    with pytest.raises(ShellError):
        shell.start_session()
    assert host.blocked  # the host was told, so it pauses
    assert shell.is_blocked and shell.activity is Activity.PAUSED
    assert not shell.bar.isVisible()


def test_inv3_minimise_while_the_agent_can_act_moves_stop_to_the_orb(shell: OverlayShell) -> None:
    """Minimise used to be ignored while the agent could act. Now the panel folds away to the orb, but only
    because the orb carries a Stop that was verified first; there is never a moment without one."""
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    assert not shell.bar.isVisible() and shell.orb.isVisible() and shell.is_collapsed
    assert shell.orb.stop.isVisible() and shell.stop_problems() == []
    shell.end_session()
    shell.show_bar()
    shell.bar.minimize.click()
    assert not shell.bar.isVisible() and shell.orb.isVisible()


def test_inv3_stop_signals_the_pause_event_before_anything_else(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.stop.click()
    assert host.pause_calls == 1
    assert host.activity_at_pause is Activity.RUNNING  # signalled before the shell changed state
    assert shell.activity is Activity.PAUSED and host.stops == 1 and shell.stop_signalled is True


def test_inv3_stop_still_pauses_the_shell_when_the_event_cannot_be_signalled(
    shell: OverlayShell, host: Host
) -> None:
    host.pause_result = False  # the guard process is not running
    shell.show_bar()
    shell.start_session()
    shell.bar.stop.click()
    assert shell.stop_signalled is False
    assert shell.activity is Activity.PAUSED and host.stops == 1  # and the host is told to stop anyway


def test_inv7_the_user_can_type_in_the_bar_only_while_the_agent_cannot_act(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.focus_bar()
    assert shell.overlay_can_take_focus()
    shell.start_session()  # the agent may act again
    assert not shell.overlay_can_take_focus()  # revoked synchronously, not at the next watchdog tick
    assert not shell.bar_guard.activation_allowed
    with pytest.raises(ShellError, match="may act"):
        shell.focus_bar()


def test_inv7_focus_is_not_available_after_a_block(shell: OverlayShell, world: World) -> None:
    shell.show_bar()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    with pytest.raises(ShellError):
        shell.focus_bar()


def test_inv7_command_text_reaches_the_host_only_from_the_bar_signal(shell: OverlayShell) -> None:
    got: list[str] = []
    shell.command_submitted.connect(got.append)
    shell.bar.input.setText("open calculator")
    shell.bar.input.returnPressed.emit()
    assert got == ["open calculator"]


def test_inv2_after_a_block_no_session_until_the_shell_recovers(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    with pytest.raises(ShellError, match="recover"):
        shell.start_session()
    world.exclude_fails = False
    shell.recover()
    assert not shell.is_blocked and shell.activity is Activity.PAUSED
    shell.start_session()
    assert state(shell) is Activity.RUNNING


def test_inv2_recover_refuses_while_a_window_is_still_not_excluded(
    shell: OverlayShell, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    world.exclude_fails = False
    from updraft_host.overlay import window as win

    monkeypatch.setattr(win, "find_unexcluded_windows", lambda: ["QMenu(?)"])
    with pytest.raises(ShellError, match="not capture-excluded"):
        shell.recover()
    assert shell.is_blocked


# ---- the review pill -----------------------------------------------------------------------------------


def test_inv5_confirm_emits_confirmed_once_and_the_agent_carries_on(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell)
    assert shell.activity is Activity.AWAITING_REVIEW
    _confirm_now(shell)
    assert host.confirmed == ["a1"] and host.cancelled == []
    assert state(shell) is Activity.RUNNING and shell._pill is None


def test_inv5_the_countdown_reaching_zero_cancels_and_never_confirms(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell, seconds=2)
    for _ in range(2):
        shell._tick()
    assert host.confirmed == [] and host.cancelled == [("a1", "timeout")]
    assert shell.activity is Activity.RUNNING  # back to what it was; the engine re-plans


def test_inv5_a_pill_that_cannot_be_excluded_is_cancelled_not_confirmed(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    shell.start_session()
    world.exclude_fails = True
    shell.request_review("Delete the folder", "a2")
    assert host.cancelled == [("a2", "unavailable")] and host.confirmed == []
    assert shell.activity is Activity.RUNNING and shell._pill is None


def test_inv5_a_pill_that_loses_its_exclusion_is_cancelled_and_the_session_pauses(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    _open_pill(shell)
    assert shell._pill is not None and shell._pill_guard is not None
    world.break_exclusion(shell._pill)
    shell._pill_guard.reverify()
    assert host.cancelled == [("a1", "blocked")] and host.confirmed == []
    assert host.blocked and shell.activity is Activity.PAUSED and shell._pill is None


def test_inv5_a_confirm_for_the_wrong_action_is_turned_into_a_cancel(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell, action_id="a1")
    assert shell._pill is not None
    shell._pill.confirmed.emit("some-other-action")
    assert host.confirmed == [] and host.cancelled == [("some-other-action", "blocked")]


def test_inv5_a_confirm_while_the_shell_is_blocked_is_never_delivered(
    shell: OverlayShell, host: Host
) -> None:
    """Defence in depth: if the pill somehow survived a block, its confirmation becomes a cancel."""
    shell.show_bar()
    _open_pill(shell)
    shell._blocked = True
    _confirm_now(shell)
    assert host.confirmed == [] and host.cancelled == [("a1", "blocked")]


def test_inv7_any_change_to_a_state_where_the_agent_may_act_revokes_focus_at_once(
    shell: OverlayShell,
) -> None:
    shell.show_bar()
    shell.focus_bar()
    assert shell.bar_guard.activation_allowed
    shell._set_state(Activity.RUNNING)  # whatever path gets there, focus goes in the same call
    assert not shell.bar_guard.activation_allowed and not shell.overlay_can_take_focus()


def test_inv5_a_confirm_after_the_session_paused_is_never_delivered(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell)
    pill = shell._pill
    assert pill is not None
    shell.pause()
    assert host.cancelled == [("a1", "paused")]
    pill.confirmed.emit("a1")  # a late signal from the dead pill
    assert host.confirmed == []


def test_inv5_stop_cancels_a_pending_review(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell)
    shell.bar.stop.click()
    assert host.cancelled == [("a1", "paused")] and host.confirmed == [] and shell.activity is Activity.PAUSED


def test_inv5_only_one_review_at_a_time(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell, action_id="a1")
    shell.request_review("Delete it", "a2")
    assert host.cancelled == [("a2", "unavailable")]
    assert shell._pending_id == "a1"  # the first review is untouched


def test_inv5_no_review_unless_the_agent_is_running(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    shell.request_review("Delete it", "a1")  # idle
    assert host.cancelled == [("a1", "unavailable")] and host.confirmed == []


def test_inv7_the_pill_takes_the_keyboard_only_while_its_review_is_pending(
    shell: OverlayShell, host: Host
) -> None:
    with pytest.raises(ShellError, match="no review"):
        shell.focus_review()
    shell.show_bar()
    _open_pill(shell)
    shell.focus_review()
    assert shell.overlay_can_take_focus()  # so the executor's gate refuses agent input meanwhile
    seen: list[bool] = []
    shell.review_confirmed.connect(lambda _id: seen.append(shell.overlay_can_take_focus()))
    _confirm_now(shell)
    assert seen == [False]  # focus was already revoked when the host heard the confirmation


def test_inv7_pill_focus_is_revoked_when_the_review_ends_any_way(shell: OverlayShell) -> None:
    shell.show_bar()
    _open_pill(shell)
    shell.focus_review()
    shell.bar.stop.click()
    assert not shell.overlay_can_take_focus()


# ---- the executor's gate, fed by the shell -------------------------------------------------------------


def _gate(shell: OverlayShell, *, foreground: int | None = 4242) -> DispatchGate:
    return DispatchGate(
        shell.overlay_can_take_focus,
        shell.agent_may_act,
        pause_state=lambda: False,
        foreground_pid=lambda: foreground,
        window_at=lambda x, y: 4242,
        own_pid=lambda: 1,
    )


def test_inv7_the_gate_refuses_input_while_the_bar_is_open_for_the_user(shell: OverlayShell) -> None:
    shell.show_bar()
    gate = _gate(shell)
    gate.agent_may_act = lambda: True  # isolate the focus check from the shell-state check
    shell.focus_bar()
    with pytest.raises(DispatchRefused) as info:
        gate.check("key")
    assert info.value.code == "overlay_has_focus"
    shell.release_bar_focus()
    gate.agent_may_act = shell.agent_may_act
    with pytest.raises(DispatchRefused) as info:
        gate.check("key")
    assert info.value.code == "shell_not_running"  # idle: the agent has nothing to do
    shell.start_session()
    gate.check("key")  # running, nobody has focus: allowed


def test_inv7_the_gate_refuses_input_while_a_review_has_the_keyboard(shell: OverlayShell) -> None:
    shell.show_bar()
    _open_pill(shell)
    shell.focus_review()
    gate = _gate(shell)
    gate.agent_may_act = lambda: True  # isolate the focus check from the shell-state check
    with pytest.raises(DispatchRefused) as info:
        gate.check("pointer", (10, 10))
    assert info.value.code == "overlay_has_focus"


def test_inv5_the_gate_refuses_everything_while_a_review_is_pending(shell: OverlayShell) -> None:
    shell.show_bar()
    _open_pill(shell)
    with pytest.raises(DispatchRefused) as info:
        _gate(shell).check("key")
    assert info.value.code == "shell_not_running"


def test_inv2_a_blocked_shell_stops_the_gate_even_if_the_host_callback_does_nothing(
    shell: OverlayShell, world: World
) -> None:
    shell.show_bar()
    shell.start_session()
    gate = _gate(shell)
    gate.check("key")
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    with pytest.raises(DispatchRefused) as info:
        gate.check("key")
    assert info.value.code == "shell_not_running"


def test_inv2_a_block_signals_the_pause_event_itself_not_only_through_the_host_callback(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    shell.start_session()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    assert host.pause_calls == 1 and host.blocked  # the shell signalled it, then told the host


# ---- the Stop button must not be removable while the agent can act (INV-3) ----------------------------


def test_inv3_wm_close_cannot_remove_the_bar_while_the_agent_can_act(
    shell: OverlayShell, app: QApplication
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.close()  # what WM_CLOSE becomes
    app.processEvents()
    assert shell.bar.isVisible() and state(shell) is Activity.RUNNING


def test_inv3_a_bar_hidden_while_running_pauses_the_session(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.hide()  # by anything: Qt internals, future code, another module
    assert host.blocked == ["command bar was hidden while the agent may act"]
    assert host.pause_calls == 1 and state(shell) is Activity.PAUSED


UNREACHABLE = [
    "not visible",
    "minimised",
    "disabled",
    "empty rectangle",
    "the Stop button is not fully on a monitor",
    "clipped to an empty region",
    "nearly transparent (alpha 0)",
    "a colour key makes part of the window see-through",
    "window 0x1234 covers the Stop button",
    "another window is at the Stop button",
]


@pytest.mark.parametrize("problem", UNREACHABLE)
def test_inv3_a_stop_button_that_cannot_be_clicked_pauses_the_session(
    shell: OverlayShell, host: Host, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    """Visible to Windows is not enough: moved off-screen, zero-sized, disabled, clipped, faint, minimised or
    covered all leave the user without a usable Stop. The watch reads Win32, not Qt."""
    shell.show_bar()
    shell.start_session()
    monkeypatch.setattr(winapi, "window_reachable", lambda h, rect: [problem])
    shell._check_bar_visible()
    assert host.blocked and problem in host.blocked[0]
    assert host.pause_calls == 1 and state(shell) is Activity.PAUSED


@pytest.mark.parametrize("problem", UNREACHABLE)
def test_inv3_no_session_starts_while_the_stop_button_cannot_be_clicked(
    shell: OverlayShell, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    shell.show_bar()
    monkeypatch.setattr(winapi, "window_reachable", lambda h, rect: [problem])
    with pytest.raises(ShellError, match=problem.split(" (")[0]):
        shell.start_session()
    assert state(shell) is Activity.IDLE


def test_inv3_an_unreadable_window_counts_as_an_unreachable_stop_button(
    shell: OverlayShell, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(h: int, rect: tuple[int, int, int, int]) -> list[str]:
        raise winapi.OverlayError("not a live window handle")

    shell.show_bar()
    monkeypatch.setattr(winapi, "window_reachable", boom)
    assert shell.stop_problems() == ["not a live window handle"]


def test_inv3_closing_the_shell_while_running_pauses_first(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    shell.start_session()
    shell.close()
    assert host.pause_calls == 1 and host.blocked == ["overlay shell closed while the agent may act"]


def test_inv3_ending_a_session_that_could_still_act_pauses_before_the_bar_is_hideable(
    shell: OverlayShell, host: Host
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.end_session()
    assert host.pause_calls == 1 and state(shell) is Activity.IDLE


def test_inv3_a_guard_block_does_not_tell_the_host_twice(
    shell: OverlayShell, world: World, host: Host
) -> None:
    shell.show_bar()
    shell.start_session()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()  # the guard hides the bar, which the Hide filter must not count again
    assert len(host.blocked) == 1


def test_inv3_stop_still_pauses_and_tells_the_host_when_signalling_the_event_raises(
    shell: OverlayShell, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> bool:
        raise OSError("handle error")

    monkeypatch.setattr(shell, "_set_pause", boom)
    shell.show_bar()
    shell.start_session()
    shell.bar.stop.click()
    assert shell.stop_signalled is False
    assert state(shell) is Activity.PAUSED and host.stops == 1


def test_inv5_a_review_whose_pill_is_already_destroyed_still_ends_in_one_cancel(
    shell: OverlayShell, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    _open_pill(shell)
    assert shell._pill is not None

    def gone(reason: str) -> None:
        raise RuntimeError("Internal C++ object already deleted.")

    monkeypatch.setattr(shell._pill, "dismiss", gone)
    shell.pause()
    assert host.cancelled == [("a1", "paused")] and host.confirmed == []
    assert shell._pill is None


def test_inv5_the_confirm_button_ignores_clicks_for_at_least_300_ms_after_the_pill_appears() -> None:
    """A click already in flight when the pill appears must not land on Confirm (INV-5)."""
    from updraft_host.ui import review_pill

    assert review_pill.ARM_DELAY_S >= 0.3


def test_inv2_ending_a_session_during_a_review_never_reports_running(shell: OverlayShell, host: Host) -> None:
    shell.show_bar()
    _open_pill(shell)
    seen: list[tuple[Activity, bool]] = []
    shell.review_cancelled.connect(lambda _a, _r: seen.append((shell.activity, shell.agent_may_act())))
    shell.end_session()
    assert seen == [(Activity.PAUSED, False)]  # no instant in which the gate would let input through


def test_inv3_the_shell_recovers_after_the_bar_was_hidden_from_outside(
    shell: OverlayShell, world: World, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qt still thinks the bar is visible after ShowWindow(SW_HIDE) from another process."""
    shell.show_bar()
    shell.start_session()
    hidden = {"on": True}
    real = winapi.window_reachable
    monkeypatch.setattr(
        winapi, "window_reachable", lambda h, rect: ["not visible"] if hidden["on"] else real(h, rect)
    )
    shell._check_bar_visible()
    assert shell.is_blocked
    hidden["on"] = False
    shell.recover()
    assert not shell.is_blocked and shell.bar.isVisible()


def test_inv3_a_failed_recovery_leaves_the_shell_blocked(
    shell: OverlayShell, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.start_session()
    world.break_exclusion(shell.bar)
    shell.bar_guard.reverify()
    world.exclude_fails = False
    monkeypatch.setattr(winapi, "is_window_visible", lambda h: False)  # the bar will not come back
    with pytest.raises(ShellError):
        shell.recover()
    assert shell.is_blocked


def test_inv3_the_event_loop_ending_pauses_the_agent_first(
    shell: OverlayShell, app: QApplication, host: Host
) -> None:
    shell.show_bar()
    shell.start_session()
    app.aboutToQuit.emit()
    assert host.pause_calls == 1 and host.blocked == ["overlay shell closed while the agent may act"]


def test_inv3_a_stop_widget_hidden_or_disabled_inside_the_bar_counts_as_unreachable(
    shell: OverlayShell,
) -> None:
    shell.show_bar()
    assert shell.stop_problems() == []
    shell.bar.stop.setEnabled(False)
    assert shell.stop_problems()
    shell.bar.stop.setEnabled(True)
    shell.bar.stop.hide()
    assert shell.stop_problems()


def test_inv3_the_stop_rectangle_handed_to_windows_is_in_physical_pixels(
    shell: OverlayShell, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, int, int, int]] = []
    monkeypatch.setattr(winapi, "window_rect", lambda h: (1000, 50, 1400, 110))

    def record(h: int, rect: tuple[int, int, int, int]) -> list[str]:
        seen.append(rect)
        return []

    monkeypatch.setattr(winapi, "window_reachable", record)
    shell.show_bar()
    shell.stop_problems()
    box = shell.bar.stop.geometry()
    scale = shell.bar.devicePixelRatioF()
    assert seen == [
        (
            1000 + round(box.left() * scale),
            50 + round(box.top() * scale),
            1000 + round((box.right() + 1) * scale),
            50 + round((box.bottom() + 1) * scale),
        )
    ]


def test_inv7_qt_accepts_focus_for_the_bar_only_while_the_user_may_type(shell: OverlayShell) -> None:
    """Regression: Qt's WindowDoesNotAcceptFocus stayed set, so clicking the bar never let the user type."""
    from PySide6.QtCore import Qt

    shell.show_bar()
    handle = shell.bar.windowHandle()
    flag = Qt.WindowType.WindowDoesNotAcceptFocus
    assert handle.flags() & flag  # nothing takes focus until the user asks: a click on the box, or the hotkey
    shell.focus_bar()
    assert not handle.flags() & flag
    shell.start_session()
    assert handle.flags() & flag  # the agent can act: no focus (INV-7)


def test_inv7_giving_focus_back_restores_qts_no_focus_flag(shell: OverlayShell) -> None:
    from PySide6.QtCore import Qt

    shell.show_bar()
    handle = shell.bar.windowHandle()
    shell.focus_bar()
    shell.release_bar_focus()
    assert handle.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not shell.bar_guard.activation_allowed


def test_clicking_the_text_box_lets_the_user_type_when_idle(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.pause()  # after Stop: the panel waits for the user, and a click on the box should still work
    shell.bar_guard.allow_activation(False)
    shell.bar.typing_requested.emit()
    assert shell.bar_guard.activation_allowed


def test_inv7_clicking_the_text_box_does_nothing_while_the_agent_can_act(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.typing_requested.emit()
    assert not shell.bar_guard.activation_allowed


def test_inv7_a_click_on_the_box_grants_focus_and_starting_revokes_it(shell: OverlayShell) -> None:
    shell.show_bar()
    assert not shell.bar_guard.activation_allowed
    shell.bar.typing_requested.emit()
    assert shell.bar_guard.activation_allowed
    shell.start_session()
    assert not shell.bar_guard.activation_allowed  # the agent can act: no focus at all
    assert not shell.overlay_can_take_focus()
