"""The dispatch gate: what the input executor checks immediately before every agent input event. Pure
logic on injected probes, plus real Win32 reads of a named event. Test names carry the invariant."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

import pytest
from updraft_host.input.gate import DispatchGate, DispatchRefused
from updraft_host.overlay import winapi

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")
ME = 1234


def make(
    *,
    paused: bool | None = False,
    running: bool = True,
    focus: bool = False,
    foreground: int | None = 999,
    hit: int | None = 999,
    cursor: tuple[int, int] = (5, 5),
) -> DispatchGate:
    return DispatchGate(
        overlay_can_take_focus=lambda: focus,
        agent_may_act=lambda: running,
        pause_state=lambda: paused,
        foreground_pid=lambda: foreground,
        window_at=lambda x, y: hit,
        cursor_pos=lambda: cursor,
        own_pid=lambda: ME,
    )


def refused(gate: DispatchGate, kind: str, point: tuple[int, int] | None = (5, 5)) -> str:
    with pytest.raises(DispatchRefused) as info:
        gate.check(kind, point)  # type: ignore[arg-type]
    return info.value.code


def test_inv2_clear_state_allows_both_kinds() -> None:
    gate = make()
    gate.check("key")
    gate.check("pointer", (5, 5))


def test_inv2_paused_refuses() -> None:
    assert refused(make(paused=True), "key") == "paused"
    assert refused(make(paused=True), "pointer") == "paused"


def test_inv3_a_missing_guard_event_refuses_because_there_is_no_hard_stop() -> None:
    assert refused(make(paused=None), "key") == "no_guard"


def test_inv2_a_probe_that_raises_refuses_instead_of_allowing() -> None:
    def boom() -> bool | None:
        raise OSError("handle error")

    gate = make()
    gate.pause_state = boom
    assert refused(gate, "key") == "pause_unreadable"
    gate = make()
    gate.overlay_can_take_focus = lambda: (_ for _ in ()).throw(RuntimeError("x"))
    assert refused(gate, "key") == "focus_unreadable"
    gate = make()
    gate.foreground_pid = lambda: (_ for _ in ()).throw(RuntimeError("x"))
    assert refused(gate, "key") == "foreground_unreadable"
    gate = make()
    gate.window_at = lambda x, y: (_ for _ in ()).throw(RuntimeError("x"))
    assert refused(gate, "pointer") == "target_unreadable"
    gate = make()
    gate.agent_may_act = lambda: (_ for _ in ()).throw(RuntimeError("x"))
    assert refused(gate, "key") == "shell_unreadable"
    gate = make()
    gate.cursor_pos = lambda: (_ for _ in ()).throw(RuntimeError("x"))
    with pytest.raises(DispatchRefused) as info:
        gate.check_cursor()
    assert info.value.code == "cursor_unreadable"


def test_inv2_a_shell_that_is_not_running_refuses_even_when_the_pause_event_is_clear() -> None:
    """A block, or a pending review, stops agent input even if the host forgot to set the event."""
    assert refused(make(running=False), "key") == "shell_not_running"
    assert refused(make(running=False), "pointer") == "shell_not_running"


def test_inv7_open_overlay_focus_refuses_both_kinds() -> None:
    assert refused(make(focus=True), "key") == "overlay_has_focus"
    assert refused(make(focus=True), "pointer") == "overlay_has_focus"


def test_inv7_keys_never_go_to_an_updraft_window_in_the_foreground() -> None:
    assert refused(make(foreground=ME), "key") == "own_window_foreground"
    assert refused(make(foreground=None), "key") == "no_foreground"


def test_inv7_a_click_elsewhere_is_fine_while_an_updraft_window_is_in_the_foreground() -> None:
    make(foreground=ME).check("pointer", (5, 5))  # activating the target window is what the click is for


def test_inv5_an_agent_click_can_never_land_on_an_updraft_window() -> None:
    """The agent must not be able to press Confirm on its own review, or Stop's neighbours, by clicking."""
    assert refused(make(hit=ME), "pointer") == "own_window_target"


def test_inv5_a_pointer_event_needs_a_target_point() -> None:
    assert refused(make(), "pointer", None) == "no_target_point"


def test_inv5_a_click_on_no_window_is_refused_because_sendinput_would_clamp_it_onto_an_edge() -> None:
    assert refused(make(hit=None), "pointer") == "no_target_window"


def test_inv5_the_cursor_check_uses_the_real_cursor_position_not_the_requested_one() -> None:
    gate = make(hit=999)
    gate.window_at = lambda x, y: ME if (x, y) == (5, 5) else 999  # the bar is at (5, 5)
    gate.check("pointer", (700, 700))  # the requested point is fine...
    with pytest.raises(DispatchRefused) as info:
        gate.check_cursor()  # ...but the cursor actually ended up on the bar
    assert info.value.code == "own_window_target"


def test_inv2_unknown_input_kinds_are_refused() -> None:
    assert refused(make(), "gesture") == "unknown_kind"


# ---- real Win32 reads ----------------------------------------------------------------------------------


@windows_only
def test_inv2_the_real_pause_event_is_read_without_being_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"Local\\UpdraftGateTest{os.getpid()}"
    monkeypatch.setattr(winapi, "PAUSE_EVENT_NAME", name)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.restype = wintypes.HANDLE
    k32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k32.SetEvent.argtypes = [wintypes.HANDLE]
    k32.ResetEvent.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    assert winapi.pause_event_state() is None  # no event yet: unknown, which the gate treats as paused
    event = k32.CreateEventW(None, True, False, name)  # manual-reset, like the guard's
    assert event
    try:
        assert winapi.pause_event_state() is False
        assert winapi.pause_event_state() is False  # reading does not consume it
        k32.SetEvent(event)
        assert winapi.pause_event_state() is True
        assert winapi.pause_event_state() is True  # manual-reset: stays set
        k32.ResetEvent(event)
        assert winapi.pause_event_state() is False
    finally:
        k32.CloseHandle(event)


@windows_only
def test_inv2_the_real_gate_refuses_when_no_guard_is_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(winapi, "PAUSE_EVENT_NAME", f"Local\\UpdraftNoGuard{os.getpid()}")
    gate = DispatchGate(overlay_can_take_focus=lambda: False, agent_may_act=lambda: True)
    assert refused(gate, "key") == "no_guard"


@windows_only
def test_inv7_real_foreground_and_hit_test_reads_return_plain_values() -> None:
    pid = winapi.foreground_window_pid()
    assert pid is None or pid > 0
    # Not -32000: Windows parks minimised windows there, so the hit test can find one
    assert winapi.window_at_point(-100000, -100000) is None  # far outside every monitor
    desktop_hit = winapi.window_at_point(0, 0)
    assert desktop_hit is None or desktop_hit > 0
    x, y = winapi.cursor_position()
    assert isinstance(x, int) and isinstance(y, int)
