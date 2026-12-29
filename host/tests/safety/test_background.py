"""Background mode goes through the same checks as SendInput, and never carries out a command twice."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from test_executor import EDIT, World, cmd
from updraft_host.input.executor import Executor, Precondition, Unfinished
from updraft_host.input.gate import DispatchRefused
from updraft_host.uia import actions
from updraft_protocol import Element

BUTTON = Element(eid="e1", type="Button", name="Save", bounds=(0, 0, 100, 40))


class Pattern:
    def __init__(self, control: Control) -> None:
        self.c = control
        self.CurrentExpandCollapseState = 0
        self.CurrentIsReadOnly = False

    def _call(self, name: str) -> None:
        self.c.calls.append(name)
        if self.c.hang:
            self.c.hang.wait(5)
        if self.c.fail:
            raise OSError("boom")

    def Invoke(self) -> None:
        self._call("Invoke")

    def Toggle(self) -> None:
        self._call("Toggle")

    def Select(self) -> None:
        self._call("Select")

    def Expand(self) -> None:
        self._call("Expand")

    @property
    def CurrentValue(self) -> str:
        return self.c.value

    def SetValue(self, text: str) -> None:
        self._call("SetValue")
        if not self.c.ignores:
            self.c.value = text


class Control:
    def __init__(self, *patterns: int) -> None:
        self.patterns = patterns
        self.calls: list[str] = []
        self.value = ""
        self.fail = self.ignores = self.covered = False
        self.hang: threading.Event | None = None
        self.disabled = False  # the top-level window, as when a modal dialog is open
        self.CurrentIsPassword = False
        self.CurrentIsEnabled = True
        self.CurrentHasKeyboardFocus = False
        self.CurrentFrameworkId = "Win32"

    def SetFocus(self) -> None:
        self.CurrentHasKeyboardFocus = True

    # the fake client
    def at(self, point: tuple[int, int], runtime_id: tuple[int, ...]) -> Any:
        return None if self.covered else self

    def window(self, point: tuple[int, int]) -> int:
        return 7

    def window_enabled(self, window: int) -> bool:
        return window == 7 and not self.disabled

    def pattern(self, element: Any, pattern_id: int) -> Any:
        return Pattern(self) if pattern_id in self.patterns else None


def hands(world: World, control: Control, wait_s: float = 2.0) -> Executor:
    executor = world.executor()
    executor.background = actions.Background(
        lambda _: (1, 2), uia=lambda: control, apartment=lambda work: work(), wait_s=wait_s
    )
    return executor


@pytest.mark.parametrize(
    ("kind", "pattern", "call"),
    [
        ("Button", actions.INVOKE, "Invoke"),
        ("CheckBox", actions.TOGGLE, "Toggle"),
        ("TabItem", actions.SELECTION_ITEM, "Select"),
        ("MenuItem", actions.EXPAND_COLLAPSE, "Expand"),
    ],
)
def test_a_click_goes_through_the_pattern_and_sends_nothing(kind: str, pattern: int, call: str) -> None:
    w, c = World(), Control(pattern)
    executor = hands(w, c)
    executor.run(cmd("click"), BUTTON.model_copy(update={"type": kind}))
    assert c.calls == [call] and w.sent == [] and executor.sent_input


@pytest.mark.parametrize("why", ["no pattern", "covered", "list item", "right click", "not in front"])
def test_the_mouse_is_used_where_no_pattern_fits(why: str) -> None:
    w, c = World(), Control(actions.INVOKE)
    element = BUTTON
    if why == "no pattern":
        c.patterns = ()
    elif why == "covered":
        c.covered = True
    elif why == "list item":
        element = BUTTON.model_copy(update={"type": "ListItem"})
    elif why == "not in front":
        w.foreground = 999
    hands(w, c).run(cmd("right_click" if why == "right click" else "click"), element)
    assert c.calls == [] and len(w.sent) == 2


@pytest.mark.safety
@pytest.mark.parametrize("change", ["paused", "no guard", "stopped", "another app on top"])
@pytest.mark.parametrize("kind", ["click", "type"])
def test_inv2_a_pattern_is_not_called_when_input_would_be_refused(change: str, kind: str) -> None:
    w, c = World(), Control(actions.INVOKE, actions.VALUE)
    if change == "paused":
        w.paused = True
    elif change == "no guard":
        w.paused = None
    elif change == "stopped":
        w.may_act = False
    else:
        w.under = 999
    element, args = (BUTTON, {}) if kind == "click" else (EDIT, {"text": "hi"})
    with pytest.raises(DispatchRefused):
        hands(w, c).run(cmd(kind, **args), element)
    assert c.calls == [] and w.sent == []


@pytest.mark.safety
def test_inv2_a_pause_after_the_control_is_found_stops_the_pattern() -> None:
    w, c = World(), Control(actions.INVOKE)
    c.SetFocus = lambda: setattr(w, "paused", True)  # type: ignore[method-assign]
    with pytest.raises(DispatchRefused):
        hands(w, c).run(cmd("click"), BUTTON)
    assert c.calls == [] and w.sent == []


@pytest.mark.safety
def test_inv5_an_unapproved_confirm_command_reaches_no_pattern() -> None:
    w, c = World(), Control(actions.INVOKE)
    with pytest.raises(DispatchRefused):
        hands(w, c).run(cmd("click", "confirm"), BUTTON)
    assert c.calls == []


def test_a_pattern_that_fails_is_not_followed_by_a_click() -> None:
    w, c = World(), Control(actions.INVOKE)
    c.fail = True
    with pytest.raises(Unfinished):
        hands(w, c).run(cmd("click"), BUTTON)
    assert c.calls == ["Invoke"] and w.sent == []


def test_a_call_that_blocks_on_a_dialog_is_not_repeated() -> None:
    w, c = World(), Control(actions.INVOKE)
    c.hang = threading.Event()
    hands(w, c, wait_s=0.1).run(cmd("click"), BUTTON)
    c.hang.set()
    assert c.calls == ["Invoke"] and w.sent == []


def test_a_slow_search_is_abandoned_and_never_acts_later() -> None:
    w, c = World(), Control(actions.INVOKE)
    release, finished = threading.Event(), threading.Event()

    def slow(work: Callable[[], None]) -> None:
        release.wait(5)
        work()
        finished.set()

    executor = w.executor()
    executor.background = actions.Background(lambda _: (1,), uia=lambda: c, apartment=slow, wait_s=0.05)
    with pytest.raises(Precondition):
        executor.run(cmd("click"), BUTTON)
    release.set()
    assert finished.wait(5) and c.calls == [] and w.sent == []


@pytest.mark.parametrize(("value", "clear"), [("", False), ("old", True)])
def test_an_empty_or_replaced_box_is_filled_without_keys(value: str, clear: bool) -> None:
    w, c = World(), Control(actions.VALUE)
    c.value = value
    hands(w, c).run(
        cmd("type", "confirm", text="hi", clear=clear),
        EDIT.model_copy(update={"value": value}),
        approved=True,
    )
    assert c.value == "hi" and c.CurrentHasKeyboardFocus and w.sent == []


@pytest.mark.parametrize("why", ["append", "web", "document", "filled meanwhile"])
def test_typing_is_used_where_set_value_could_differ(why: str) -> None:
    w, c = World(), Control(actions.VALUE)
    element = EDIT
    if why == "append":
        element, c.value = EDIT.model_copy(update={"value": "old"}), "old"
    elif why == "web":
        c.CurrentFrameworkId = "Chrome"
    elif why == "document":
        element = EDIT.model_copy(update={"type": "Document"})
    else:
        c.value = "new text"
    hands(w, c).run(cmd("type", text="hi"), element)
    assert c.calls == []
    assert any(e.type == 1 for batch in w.sent for e in batch)


def test_a_box_that_reads_unchanged_is_not_typed_into_again() -> None:
    w, c = World(), Control(actions.VALUE)
    c.ignores = True
    with pytest.raises(Unfinished):
        hands(w, c).run(cmd("type", text="hi"), EDIT)
    assert c.calls == ["SetValue"] and w.sent == []


@pytest.mark.safety
def test_inv8_a_password_field_is_never_given_a_value() -> None:
    w, c = World(), Control(actions.VALUE)
    c.CurrentIsPassword = True
    w.password = True
    with pytest.raises(DispatchRefused, match="password"):
        hands(w, c).run(cmd("type", text="hi"), EDIT)
    assert c.calls == []


@pytest.mark.parametrize("how", ["blocks", "raises"])
@pytest.mark.parametrize("kind", ["click", "type"])
def test_inv5_a_dialog_that_focusing_opens_gets_neither_pattern_nor_click(kind: str, how: str) -> None:
    w, c, release = World(), Control(actions.INVOKE, actions.VALUE), threading.Event()

    def focus() -> None:
        c.covered = True
        if how == "blocks":
            release.wait(5)
        raise OSError("a dialog opened")

    c.SetFocus = focus  # type: ignore[method-assign]
    command = cmd("click") if kind == "click" else cmd("type", text="hi")
    with pytest.raises(Precondition):
        hands(w, c, wait_s=0.1).run(command, BUTTON if kind == "click" else EDIT)
    release.set()
    assert c.calls == [] and w.sent == []


@pytest.mark.safety
@pytest.mark.parametrize("kind", ["click", "type"])
def test_inv5_a_dialog_that_disables_the_window_without_covering_the_control_stops_it(kind: str) -> None:
    w, c = World(), Control(actions.INVOKE, actions.VALUE)

    def focus() -> None:
        c.disabled = c.CurrentHasKeyboardFocus = True

    c.SetFocus = focus  # type: ignore[method-assign]
    command = cmd("click") if kind == "click" else cmd("type", text="hi")
    with pytest.raises(Precondition):
        hands(w, c).run(command, BUTTON if kind == "click" else EDIT)
    assert c.calls == [] and w.sent == []


@pytest.mark.parametrize("kind", ["click", "type"])
def test_inv2_an_abandoned_action_never_moves_the_focus_later(kind: str) -> None:
    w, c, release = World(), Control(actions.INVOKE, actions.VALUE), threading.Event()
    focused: list[int] = []
    finished = threading.Event()
    c.SetFocus = lambda: focused.append(1)  # type: ignore[method-assign]

    def late(work: Callable[[], None]) -> None:
        release.wait(5)
        work()
        finished.set()

    executor = w.executor()
    executor.background = actions.Background(lambda _: (1, 2), uia=lambda: c, apartment=late, wait_s=0.05)
    command = cmd("click") if kind == "click" else cmd("type", text="hi")
    element = BUTTON if kind == "click" else EDIT
    with pytest.raises(Precondition):
        executor.run(command, element)
    release.set()
    assert finished.wait(5)
    assert focused == [] and c.calls == [] and w.sent == []
    executor.run(command, element)  # asked again, a control this slow gets the mouse and keyboard
    assert c.calls == [] and w.sent


def test_the_next_command_still_uses_the_mouse_for_a_control_that_was_too_slow() -> None:
    w, c, kept = World(), Control(actions.INVOKE), set[tuple[int, ...]]()

    def command() -> Executor:  # the app makes a new pair for every command
        executor = w.executor()
        executor.background = actions.Background(
            lambda _: (1, 2),
            uia=lambda: c,
            apartment=lambda work: (threading.Event().wait(0.2), work()),
            wait_s=0.05,
            mouse_only=kept,
        )
        return executor

    with pytest.raises(Precondition):
        command().run(cmd("click"), BUTTON)
    command().run(cmd("click"), BUTTON)
    assert c.calls == [] and w.sent


def test_inv10_a_value_still_being_set_is_not_reported_as_done() -> None:
    w, c = World(), Control(actions.VALUE)
    c.hang = threading.Event()
    with pytest.raises(Unfinished):
        hands(w, c, wait_s=0.05).run(cmd("type", text="hi"), EDIT)
    c.hang.set()
    assert w.sent == []
