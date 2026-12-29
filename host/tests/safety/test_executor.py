"""The executor sends nothing unless the gate AND the allowlisted-target check pass, per event."""

import contextlib
from collections.abc import Sequence
from typing import Any

import pytest
from updraft_host.input import sendinput as si
from updraft_host.input.executor import Executor, Precondition, Unfinished, combo_events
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
        self.follow = False

    def send(self, events: Sequence[si.INPUT]) -> None:
        self.sent.append(list(events))
        if self.follow:  # the real pointer goes where the last absolute move put it
            for e in events:
                if e.type == 0:
                    self.cursor = (round(e.mi.dx * 1920 / 65536 - 0.5), round(e.mi.dy * 1080 / 65536 - 0.5))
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
            root_at=lambda x, y: 7,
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


def _gliding(w: World, told: list[Any] | None = None) -> Executor:
    ex = w.executor()
    ex.glide_ms = 250
    if told is not None:
        ex.announce = lambda start, end, ms: told.append((start, end, ms))
    return ex


def _moves(w: World) -> list[tuple[int, int]]:
    out = []
    for batch in w.sent:
        for e in batch:
            if e.type == 0 and not (e.mi.dwFlags & (si.LEFTDOWN | si.LEFTUP)):
                out.append((round(e.mi.dx * 1920 / 65536 - 0.5), round(e.mi.dy * 1080 / 65536 - 0.5)))
    return out


def test_adr0012_the_pointer_travels_to_its_target_in_steps_and_ends_on_it() -> None:
    w = World()
    w.cursor, w.follow = (900, 700), True
    told: list[Any] = []
    _gliding(w, told).run(cmd("click"), EDIT)
    moves = _moves(w)
    assert len(moves) > 6  # a path, not a jump
    assert moves[-1] == (50, 20) and buttons(w) == 1
    xs = [m[0] for m in moves]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True)  # one direction
    assert told == [((900, 700), (50, 20), 250)]


def test_adr0012_the_cursor_is_told_where_the_pointer_is_going() -> None:
    w = World()
    w.cursor, w.follow = (900, 700), True
    told: list[Any] = []
    _gliding(w, told).run(cmd("click"), EDIT)
    assert told == [((900, 700), (50, 20), 250)]
    assert len(_moves(w)) > 6 and _moves(w)[-1] == (50, 20)


@pytest.mark.safety
def test_inv2_a_pause_in_the_middle_of_the_glide_stops_it_before_any_click() -> None:
    w = World()
    w.cursor = (900, 700)
    w.after_send = lambda n: setattr(w, "paused", n >= 3)
    with pytest.raises(DispatchRefused):
        _gliding(w).run(cmd("click"), EDIT)
    assert buttons(w) == 0 and len(w.sent) == 3


@pytest.mark.safety
def test_inv7_the_glide_stops_if_an_overlay_takes_focus() -> None:
    w = World()
    w.cursor = (900, 700)
    ex = _gliding(w)
    ex.gate.overlay_can_take_focus = lambda: w.after_send is None and len(w.sent) >= 2
    with pytest.raises(DispatchRefused):
        ex.run(cmd("click"), EDIT)
    assert buttons(w) == 0


def test_adr0012_without_a_glide_the_pointer_still_jumps() -> None:
    w = World()
    w.cursor, w.follow = (900, 700), True
    w.executor().run(cmd("click"), EDIT)
    assert len(w.sent) == 2


@pytest.mark.safety
def test_inv2_a_glide_that_starts_paused_tells_the_cursor_nothing_and_sends_nothing() -> None:
    w = World()
    w.cursor, w.follow, w.paused = (900, 700), True, True
    told: list[Any] = []
    with pytest.raises(DispatchRefused):
        _gliding(w, told).run(cmd("click"), EDIT)
    assert told == [] and w.sent == []


@pytest.mark.safety
def test_inv2_the_final_move_is_checked_for_a_pause_too() -> None:
    w = World()
    w.cursor, w.follow = (900, 700), True
    steps = {"n": 0}

    def after(n: int) -> None:
        steps["n"] = n
        w.paused = n >= 12  # the last intermediate step has just gone out

    w.after_send = after
    with pytest.raises(DispatchRefused):
        _gliding(w).run(cmd("click"), EDIT)
    assert buttons(w) == 0


def test_inv10_a_precondition_failing_after_typing_began_is_unfinished_not_failed() -> None:
    w = World()

    def cut_off(n: int) -> None:
        if n == 3:
            raise Precondition("cut off")

    w.after_send = cut_off
    with pytest.raises(Unfinished, match="cut off"):
        w.executor().run(cmd("type", text="ab"), EDIT)
    assert len(w.sent) == 3  # move, click, "a"


@pytest.mark.parametrize(
    ("change", "sent"),
    [({"paused": True}, False), ({"under": 999}, False), ({"password": True}, True)],
    ids=["paused", "another-window", "password-after-the-click"],
)
def test_inv10_the_executor_says_whether_any_input_went_out(change: dict[str, Any], sent: bool) -> None:
    w = World()
    vars(w).update(change)
    hands = w.executor()
    with pytest.raises(DispatchRefused):
        hands.run(cmd("type", text="abc"), EDIT)
    assert hands.sent_input is sent


FILLED = EDIT.model_copy(update={"value": "old"})


def _key_downs(batch: list[si.INPUT]) -> list[int]:
    return [e.ki.wVk for e in batch if e.type == 1 and not e.ki.dwFlags & si.KEY_UP]


@pytest.mark.parametrize("kind", ["Edit", "Document"])
def test_typing_without_clear_goes_after_the_text_that_is_there(kind: str) -> None:
    w = World()
    w.executor().run(cmd("type", text="hi"), FILLED.model_copy(update={"type": kind}))
    assert _key_downs(w.sent[2]) == [0x11, 0x23]  # ctrl+end, after the click and before the first character
    assert len(w.sent) == 5
    assert all(e.ki.dwExtraInfo == 0x55504452 for batch in w.sent[2:] for e in batch)


def test_typing_into_an_empty_box_presses_no_extra_key() -> None:
    w = World()
    w.executor().run(cmd("type", text="hi"), EDIT)
    assert len(w.sent) == 4


@pytest.mark.safety
@pytest.mark.parametrize(
    ("change", "value"), [("paused", True), ("foreground", 999)], ids=["paused", "focus-stolen"]
)
def test_inv2_the_key_that_moves_the_caret_is_checked_first(change: str, value: object) -> None:
    w = World()
    w.after_send = lambda n: setattr(w, change, value) if n == 2 else None
    with pytest.raises(DispatchRefused):
        w.executor().run(cmd("type", text="hi"), FILLED)
    assert len(w.sent) == 2  # move, click


@pytest.mark.parametrize("text", ["ab\nc", "ab\tc", "ab\rc", "ab\x00", "ab\ud800"])
def test_text_that_cannot_be_typed_is_refused_before_the_click(text: str) -> None:
    w = World()
    hands = w.executor()
    with pytest.raises(Precondition) as raised:
        hands.run(cmd("type", text=text), EDIT)
    assert not isinstance(raised.value, Unfinished)
    assert w.sent == [] and hands.sent_input is False


def test_line_breaks_are_still_typed_into_a_document() -> None:
    w = World()
    w.executor().run(cmd("type", text="a\r\nb"), EDIT.model_copy(update={"type": "Document"}))
    assert _key_downs(w.sent[3]) == [0x0D]


@pytest.mark.parametrize("kind", ["ComboBox", "Spinner"])
def test_typing_never_presses_end_in_a_list_or_spinner(kind: str) -> None:
    w = World()
    w.executor().run(cmd("type", text="hi"), FILLED.model_copy(update={"type": kind}))
    assert len(w.sent) == 4  # move, click, "h", "i"


def test_a_right_click_uses_the_right_button_and_a_hover_none() -> None:
    w = World()
    w.executor().run(cmd("right_click"), EDIT)
    flags = [e.mi.dwFlags for batch in w.sent for e in batch]
    assert sum(bool(f & si.RIGHTDOWN) for f in flags) == 1 == sum(bool(f & si.RIGHTUP) for f in flags)
    assert buttons(w) == 0
    w = World()
    w.executor().run(cmd("hover"), EDIT)
    assert w.sent and all(not e.mi.dwFlags & (si.LEFTDOWN | si.RIGHTDOWN) for b in w.sent for e in b)


BIN = Element(eid="e2", type="ListItem", name="Done", bounds=(300, 200, 400, 240))
DRAG_END = (350, 220)


def drag(world: World, **extra: Any) -> None:
    world.follow = True
    hands = world.executor()
    hands.run(cmd("drag", "confirm", to="e2"), EDIT, approved=True, drop=extra.get("drop", BIN))


def flagged(world: World, flag: int) -> list[int]:
    """The indices of the SendInput calls that carry ``flag``."""
    return [i for i, batch in enumerate(world.sent) for e in batch if e.type == 0 and e.mi.dwFlags & flag]


def escapes(world: World) -> int:
    return sum(_key_downs(batch).count(0x1B) for batch in world.sent)


def test_a_drag_presses_on_the_source_moves_and_releases_on_the_destination() -> None:
    w = World()
    drag(w)
    (down,), (up,) = flagged(w, si.LEFTDOWN), flagged(w, si.LEFTUP)
    assert up - down > 2 and up == len(w.sent) - 1  # the pointer travels with the button held
    assert w.cursor == DRAG_END and escapes(w) == 0


@pytest.mark.parametrize(
    ("change", "keys"), [({"paused": True}, 0), ({"may_act": False}, 0), ({"under": 999}, 1)]
)
def test_inv2_a_drag_cut_off_releases_the_button_and_sends_no_key_after_a_pause(
    change: dict[str, Any], keys: int
) -> None:
    w = World()

    def stop(n: int) -> None:
        if n == 4:  # the button is down and the pointer is on its way
            for name, value in change.items():
                setattr(w, name, value)

    w.after_send = stop
    with pytest.raises(DispatchRefused):
        drag(w)
    assert len(flagged(w, si.LEFTDOWN)) == 1 == len(flagged(w, si.LEFTUP))
    assert flagged(w, si.LEFTUP) == [len(w.sent) - 1]  # nothing after the release
    assert escapes(w) == keys  # cancelled first, unless a pause forbids any more input
    assert w.sent[-1][0].mi.dwFlags == si.LEFTUP  # released where the pointer is, without moving it


@pytest.mark.parametrize("error", [OSError, RuntimeError, KeyboardInterrupt])
def test_the_button_is_released_after_any_exception(error: type[BaseException]) -> None:
    w = World()

    def fail(n: int) -> None:
        if n == 4:
            raise error("boom")

    w.after_send = fail
    with pytest.raises(error):
        drag(w)
    assert flagged(w, si.LEFTUP) == [len(w.sent) - 1]


def test_the_button_is_released_if_pressing_it_failed_half_way() -> None:
    w = World()

    def fail(n: int) -> None:
        if n == 2:  # move, then move and button-down
            raise OSError("partly injected")

    w.after_send = fail
    with pytest.raises(OSError):
        drag(w)
    assert flagged(w, si.LEFTUP) == [len(w.sent) - 1]


def test_no_escape_goes_to_another_app_but_the_button_is_still_released() -> None:
    w = World()

    def stolen(n: int) -> None:
        if n == 4:
            w.paused, w.foreground = True, 999

    w.after_send = stolen
    with pytest.raises(DispatchRefused):
        drag(w)
    assert escapes(w) == 0 and flagged(w, si.LEFTUP) == [len(w.sent) - 1]


@pytest.mark.parametrize("owner", [999, None, 1])
def test_inv5_a_drag_to_another_window_never_presses_the_button(owner: int | None) -> None:
    w = World()
    w.executor()
    original = DispatchGate.check

    def check(self: DispatchGate, kind: Any, point: tuple[int, int] | None = None) -> None:
        if point == DRAG_END:
            w.under = owner
        original(self, kind, point)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DispatchGate, "check", check)
        with pytest.raises(DispatchRefused):
            drag(w)
    assert w.sent == []


def test_a_drag_needs_a_destination() -> None:
    w = World()
    with pytest.raises(Precondition):
        drag(w, drop=None)
    assert w.sent == []


@pytest.mark.parametrize("pause_at", [0.05, 0.15, 0.25, 0.35])
@pytest.mark.parametrize("end", [BIN, EDIT.model_copy(update={"eid": "e2", "bounds": (2, 2, 100, 40)})])
def test_inv1_a_pause_during_a_drag_releases_the_button_within_100ms(end: Element, pause_at: float) -> None:
    w = World()
    w.follow, now, released = True, [0.0], []

    def sleep(seconds: float) -> None:
        now[0] += seconds
        if flagged(w, si.LEFTDOWN) and now[0] >= pause_at:
            w.paused = True

    hands = w.executor()
    hands.sleep, hands.glide_ms = sleep, 250
    w.after_send = lambda n: released.append(now[0]) if flagged(w, si.LEFTUP) else None
    with contextlib.suppress(DispatchRefused):
        hands.run(cmd("drag", "confirm", to="e2"), EDIT, approved=True, drop=end)
    if w.paused:
        assert released and released[0] - pause_at <= 0.1


@pytest.mark.parametrize("after", [2, None])
def test_inv5_a_drop_goes_only_to_the_window_that_was_there_before_the_pick_up(after: int | None) -> None:
    w = World()
    w.follow = True
    hands = w.executor()
    now = [7]
    hands.root_at = lambda x, y: now[0]
    if after:  # the same app puts another of its windows over the destination while the button is down
        w.after_send = lambda n: now.__setitem__(0, 8) if n == after else None
    command = cmd("drag", "confirm", to="e2")
    if after:
        with pytest.raises(DispatchRefused, match="another window"):
            hands.run(command, EDIT, approved=True, drop=BIN)
        assert escapes(w) == 1 and flagged(w, si.LEFTUP) == [len(w.sent) - 1]  # cancelled, then released
        assert w.cursor != DRAG_END  # taken back first, so an app that ignores Esc drops nothing there
    else:
        hands.run(command, EDIT, approved=True, drop=BIN)
        assert escapes(w) == 0 and flagged(w, si.LEFTUP) == [len(w.sent) - 1]


@pytest.mark.parametrize("lookup", [None, lambda x, y: None])
def test_inv5_nothing_is_picked_up_if_the_drop_window_cannot_be_told(lookup: Any) -> None:
    w = World()
    hands = w.executor()
    hands.root_at = lookup
    with pytest.raises(DispatchRefused, match="cannot tell"):
        hands.run(cmd("drag", "confirm", to="e2"), EDIT, approved=True, drop=BIN)
    assert w.sent == []
