"""The executor sends nothing unless the gate AND the allowlisted-target check pass, per event."""

from collections.abc import Sequence
from typing import Any

import pytest
from updraft_host.input import sendinput as si
from updraft_host.input.executor import Executor, Precondition, combo_events
from updraft_host.input.gate import DispatchGate, DispatchRefused
from updraft_protocol import Command, Element

TARGET = 4242


class World:
    def __init__(self) -> None:
        self.paused: bool | None = False
        self.may_act = True
        self.foreground: int | None = TARGET
        self.under: int | None = TARGET
        self.cursor = (50, 20)
        self.password = False
        self.sent: list[list[si.INPUT]] = []
        self.after_send: Any = None

    def send(self, events: Sequence[si.INPUT]) -> None:
        self.sent.append(list(events))
        if self.after_send:
            self.after_send(len(self.sent))

    def executor(self) -> Executor:
        gate = DispatchGate(
            overlay_can_take_focus=lambda: False,
            agent_may_act=lambda: self.may_act,
            pause_state=lambda: self.paused,
            foreground_pid=lambda: self.foreground,
            window_at=lambda x, y: self.under,
            cursor_pos=lambda: self.cursor,
            own_pid=lambda: 1,
        )
        return Executor(
            gate,
            TARGET,
            focus_is_password=lambda: self.password,
            send=self.send,
            desktop=lambda: (0, 0, 1920, 1080),
            sleep=lambda s: None,
        )


EDIT = Element(eid="e1", type="Edit", name="Name", value="", bounds=(0, 0, 100, 40))


def cmd(kind: Any, verdict: Any = "allow", **args: Any) -> Command:
    return Command(cid="c", kind=kind, target="e1", verdict=verdict, args=args)


def buttons(world: World) -> int:
    return sum(1 for batch in world.sent for e in batch if e.type == 0 and e.mi.dwFlags & si.LEFTDOWN)


def test_a_click_moves_then_presses_in_one_call() -> None:
    w = World()
    w.executor().run(cmd("click"), EDIT)
    assert len(w.sent) == 2 and buttons(w) == 1 and len(w.sent[1]) == 3


@pytest.mark.parametrize("paused", [True, None])
def test_inv2_nothing_is_sent_while_paused_or_without_a_guard(paused: bool | None) -> None:
    w = World()
    w.paused = paused
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click"), EDIT)
    assert w.sent == []


def test_inv2_a_pause_between_the_move_and_the_click_stops_the_click() -> None:
    w = World()
    w.after_send = lambda n: setattr(w, "paused", True)
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click"), EDIT)
    assert buttons(w) == 0


def test_inv2_a_pause_mid_word_stops_the_rest_of_the_word() -> None:
    w = World()
    w.after_send = lambda n: setattr(w, "paused", True) if n == 4 else None
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("type", text="abcdef"), EDIT)
    assert len(w.sent) == 4  # move, click, "a", "b"


def test_inv4_a_denied_command_sends_nothing() -> None:
    w = World()
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click", verdict="deny"), EDIT)
    assert w.sent == []


@pytest.mark.parametrize("owner", [999, None, 1])
def test_inv5_a_click_on_any_other_window_is_refused(owner: int | None) -> None:
    w = World()
    w.under = owner
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click"), EDIT)
    assert w.sent == []


def test_inv5_a_window_that_appears_under_the_cursor_after_the_move_is_not_clicked() -> None:
    w = World()
    w.after_send = lambda n: setattr(w, "under", 999)
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click"), EDIT)
    assert buttons(w) == 0


def test_inv5_the_real_cursor_position_is_checked_before_the_button() -> None:
    w = World()
    w.cursor = (900, 900)  # the move did not land
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("click"), EDIT)
    assert buttons(w) == 0


@pytest.mark.parametrize("foreground", [999, None, 1])
def test_inv7_keys_go_only_to_the_allowed_app(foreground: int | None) -> None:
    w = World()
    w.foreground = foreground
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("press", keys="enter"), None)
    assert w.sent == []


def test_inv7_focus_stolen_mid_word_stops_typing() -> None:
    w = World()
    w.after_send = lambda n: setattr(w, "foreground", 999) if n == 3 else None
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("type", text="abcdef"), EDIT)
    assert len(w.sent) == 3


def test_inv8_nothing_is_typed_into_a_password_field() -> None:
    w = World()
    w.password = True
    with pytest.raises(DispatchRefused, match="password"):
        w.executor().run(cmd("type", text="abc"), EDIT)
    assert len(w.sent) == 2  # only the click that focused it


def test_a_line_break_is_not_typed_into_a_single_line_field() -> None:
    w = World()
    with pytest.raises(Precondition):
        w.executor().run(cmd("type", text="a\nb"), EDIT)


@pytest.mark.parametrize("keys", ["win+r", "alt+f4", "alt+tab", "ctrl+alt+delete"])
def test_inv4_system_combinations_cannot_be_expressed(keys: str) -> None:
    with pytest.raises(Precondition):
        combo_events(keys)


def test_every_injected_event_carries_the_agent_tag() -> None:
    w = World()
    w.executor().run(cmd("type", text="hi", clear=True), EDIT)
    for batch in w.sent:
        for e in batch:
            assert (e.mi if e.type == 0 else e.ki).dwExtraInfo == 0x55504452


@pytest.mark.parametrize("value", ["what the user wrote", None])
def test_inv5_text_that_is_there_now_is_not_cleared_without_approval(value: str | None) -> None:
    w = World()
    with pytest.raises(DispatchRefused, match="needs approval"):
        w.executor().run(cmd("type", text="hi", clear=True), EDIT.model_copy(update={"value": value}))
    assert w.sent == []


def test_a_vanished_target_sends_nothing() -> None:
    w = World()
    with pytest.raises(Precondition):
        w.executor().run(cmd("click"), None)
    assert w.sent == []


def test_inv5_a_confirm_command_sends_nothing_without_the_users_approval() -> None:
    w = World()
    with pytest.raises(DispatchRefused, match="approval"):
        w.executor().run(cmd("click", verdict="confirm"), EDIT)
    assert w.sent == []


def test_inv5_a_confirm_command_runs_once_approved() -> None:
    w = World()
    w.executor().run(cmd("click", verdict="confirm"), EDIT, approved=True)
    assert buttons(w) == 1


def test_inv1_a_partly_injected_combination_releases_its_keys() -> None:
    w = World()

    def fail_first(n: int) -> None:
        if n == 1:
            raise OSError("blocked part way")

    w.after_send = fail_first
    with pytest.raises(OSError):
        w.executor().run(cmd("press", keys="ctrl+a"), None)
    assert len(w.sent) == 2 and all(e.ki.dwFlags & si.KEY_UP for e in w.sent[1])
