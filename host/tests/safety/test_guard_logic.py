"""INV-1 and INV-3: what the guard treats as the user taking over."""

import pytest
from updraft_host.guard.logic import GuardLogic
from updraft_host.input.tag import AGENT_TAG


def armed() -> GuardLogic:
    logic = GuardLogic()
    logic.arm()
    assert logic.on_mouse(True, 100, 100, False, 0) is None  # first sample sets the anchor
    return logic


def test_inv1_physical_mouse_move_beyond_4px_pauses() -> None:
    assert armed().on_mouse(True, 105, 100, False, 0) == "mouse"


def test_inv1_jitter_within_4px_does_not_pause() -> None:
    assert armed().on_mouse(True, 104, 96, False, 0) is None


def test_inv1_slow_drift_adds_up() -> None:
    logic = armed()
    assert logic.on_mouse(True, 103, 100, False, 0) is None
    assert logic.on_mouse(True, 106, 100, False, 0) == "mouse"


def test_inv1_any_physical_button_pauses() -> None:
    assert armed().on_mouse(False, 100, 100, False, 0) == "mouse"


def test_inv1_any_physical_key_pauses() -> None:
    assert armed().on_key(0x41, True, False, 0, 0.0) == "keyboard"


def test_inv1_the_agents_own_events_do_not_pause() -> None:
    logic = armed()
    assert logic.on_mouse(True, 900, 900, True, AGENT_TAG) is None
    assert logic.on_mouse(False, 900, 900, True, AGENT_TAG) is None
    assert logic.on_key(0x41, True, True, AGENT_TAG, 0.0) is None
    assert logic.armed


def test_inv1_movement_is_measured_from_where_the_agent_left_the_pointer() -> None:
    logic = armed()
    logic.on_mouse(True, 900, 900, True, AGENT_TAG)
    assert logic.on_mouse(True, 902, 900, False, 0) is None
    assert logic.on_mouse(True, 910, 900, False, 0) == "mouse"


@pytest.mark.parametrize(("injected", "extra"), [(True, 0), (True, 123), (False, AGENT_TAG)])
def test_inv1_other_injected_input_or_a_tag_without_the_injected_flag_counts_as_the_user(
    injected: bool, extra: int
) -> None:
    assert armed().on_key(0x41, True, injected, extra, 0.0) == "keyboard"


def test_nothing_pauses_while_disarmed() -> None:
    logic = GuardLogic()
    assert logic.on_key(0x41, True, False, 0, 0.0) is None
    assert logic.on_mouse(False, 1, 1, False, 0) is None


def test_inv3_esc_twice_within_a_second_stops_even_when_disarmed() -> None:
    logic = GuardLogic()
    assert logic.on_key(0x1B, True, False, 0, 10.0) is None
    assert logic.on_key(0x1B, False, False, 0, 10.1) is None
    assert logic.on_key(0x1B, True, False, 0, 10.8) == "esc_esc"


def test_inv3_two_slow_escapes_are_not_a_stop() -> None:
    logic = GuardLogic()
    logic.on_key(0x1B, True, False, 0, 10.0)
    logic.on_key(0x1B, False, False, 0, 10.1)
    assert logic.on_key(0x1B, True, False, 0, 11.5) is None


def test_inv3_holding_escape_is_one_press() -> None:
    logic = GuardLogic()
    logic.on_key(0x1B, True, False, 0, 10.0)
    assert logic.on_key(0x1B, True, False, 0, 10.5) is None


def test_inv3_the_agent_cannot_press_the_stop_chord() -> None:
    logic = GuardLogic()
    logic.on_key(0x1B, True, True, AGENT_TAG, 10.0)
    assert logic.on_key(0x1B, True, True, AGENT_TAG, 10.2) is None


def test_inv12_a_pause_disarms_until_armed_again() -> None:
    logic = armed()
    assert logic.on_key(0x41, True, False, 0, 0.0) == "keyboard"
    assert not logic.armed


def test_inv3_arming_is_refused_for_a_moment_after_esc_twice() -> None:
    logic = GuardLogic()
    assert logic.may_arm(0.0)
    assert logic.on_key(0x1B, True, False, 0, 10.0) is None
    logic.on_key(0x1B, False, False, 0, 10.05)
    assert logic.on_key(0x1B, True, False, 0, 10.2) == "esc_esc"
    assert not logic.may_arm(10.5)  # a command already on its way cannot undo the stop
    assert logic.may_arm(12.0)


def test_adr0012_the_guard_is_idle_until_a_click_or_keystroke_is_about_to_run() -> None:
    logic = GuardLogic()  # a running shell command: nothing armed, so moving the mouse pauses nothing
    assert logic.on_mouse(True, 100, 100, False, 0) is None
    assert logic.on_mouse(True, 400, 400, False, 0) is None
    assert logic.on_key(0x41, True, False, 0, 1.0) is None


def test_inv1_slow_user_motion_during_the_agents_glide_pauses() -> None:
    logic = GuardLogic()
    logic.arm()
    x = 100
    for _ in range(12):  # the agent moves (tagged) every step; the user nudges 2 px between two of them
        assert logic.on_mouse(True, x, 100, True, AGENT_TAG) is None
        x += 2
        reason = logic.on_mouse(True, x, 100, False, 0)  # a physical move
        if reason:
            assert reason == "mouse"
            return
        x += 3  # the agent's next step carries the pointer on
    raise AssertionError("a hand on the mouse for the whole glide was never noticed")


def test_inv1_the_agents_own_steps_never_pause_it() -> None:
    logic = GuardLogic()
    logic.arm()
    for i in range(40):
        assert logic.on_mouse(True, 100 + 20 * i, 100, True, AGENT_TAG) is None


def test_inv1_arm_resets_the_travel_count() -> None:
    logic = GuardLogic()
    logic.arm()
    for x in (100, 104, 100):  # jitter inside the 4 px anchor: 8 px of travel, no pause
        assert logic.on_mouse(True, x, 100, False, 0) is None
    logic.arm()  # the next command starts afresh
    for x in (100, 104, 100):
        assert (
            logic.on_mouse(True, x, 100, False, 0) is None
        )  # 16 px in all would have paused without the reset
