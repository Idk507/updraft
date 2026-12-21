"""INV-11 overlay layer: real Win32 calls on a hidden window, guard logic on a fake window world, and the
live capture proof (desktop only). Test names carry the invariant they protect."""

from __future__ import annotations

import ctypes
import functools
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")
HOST = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


def _create_hidden_window() -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]  # fmt: skip
    style = 0x80000000  # WS_POPUP: top-level, never shown
    hwnd = user32.CreateWindowExW(0, "STATIC", "updraft-test", style, 0, 0, 10, 10, None, None, None, None)
    assert hwnd
    return int(hwnd)


def _destroy(hwnd: int) -> None:
    user32 = ctypes.WinDLL("user32")
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow(wintypes.HWND(hwnd))


@pytest.fixture
def hidden_hwnd() -> Iterator[int]:
    """A real top-level window that is never shown, made with plain Win32 (no Qt platform needed)."""
    hwnd = _create_hidden_window()
    yield hwnd
    _destroy(hwnd)


# ---- winapi, real handle ----------------------------------------------------------------------------


@windows_only
def test_inv11_exclude_from_capture_reads_back(hidden_hwnd: int) -> None:
    assert winapi.get_display_affinity(hidden_hwnd) == winapi.WDA_NONE
    assert not winapi.is_excluded_from_capture(hidden_hwnd)
    winapi.exclude_from_capture(hidden_hwnd)
    assert winapi.get_display_affinity(hidden_hwnd) == winapi.WDA_EXCLUDEFROMCAPTURE
    assert winapi.is_excluded_from_capture(hidden_hwnd)


@windows_only
def test_inv11_ex_style_bits_add_and_remove(hidden_hwnd: int) -> None:
    now = winapi.set_ex_style_bits(hidden_hwnd, add=winapi.WS_EX_TRANSPARENT | winapi.WS_EX_NOACTIVATE)
    assert now & winapi.WS_EX_TRANSPARENT and now & winapi.WS_EX_NOACTIVATE
    now = winapi.set_ex_style_bits(hidden_hwnd, remove=winapi.WS_EX_TRANSPARENT)
    assert not now & winapi.WS_EX_TRANSPARENT and now & winapi.WS_EX_NOACTIVATE


@windows_only
def test_inv11_topmost_needs_setwindowpos(hidden_hwnd: int) -> None:
    winapi.set_topmost(hidden_hwnd)
    style = winapi.get_ex_style(hidden_hwnd)
    assert style & winapi.WS_EX_TOPMOST, (
        f"style {style:#x}, foreground pid {winapi.foreground_window_pid()}, ours {os.getpid()}"
    )


@windows_only
def test_inv11_dead_or_null_handles_raise() -> None:
    destroyed = _create_hidden_window()
    _destroy(destroyed)  # a handle that really was live
    for bad in (0, destroyed):
        with pytest.raises(winapi.OverlayError):
            winapi.exclude_from_capture(bad)
        with pytest.raises(winapi.OverlayError):
            winapi.get_ex_style(bad)
        assert not winapi.is_excluded_from_capture(bad)


@windows_only
def test_inv1_never_touches_another_process_window() -> None:
    """The helpers change window behaviour, so they must refuse windows this process does not own."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetShellWindow.restype = wintypes.HWND
    shell = int(user32.GetShellWindow() or 0)
    if not shell:
        pytest.skip("no shell window in this session")
    with pytest.raises(winapi.OverlayError, match="another process"):
        winapi.set_ex_style_bits(shell, add=winapi.WS_EX_TRANSPARENT)
    with pytest.raises(winapi.OverlayError, match="another process"):
        winapi.hide_window(shell)
    with pytest.raises(winapi.OverlayError, match="another process"):
        winapi.exclude_from_capture(shell)


def test_inv11_old_windows_build_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before build 19041 the flag degrades to a black box in captures, which is not INV-11, so refuse."""
    monkeypatch.setattr(winapi, "windows_build", lambda: 18363)
    with pytest.raises(winapi.OverlayError, match="19041"):
        winapi.exclude_from_capture(1234)


# ---- guard logic on a fake window world ----------------------------------------------------------------


class _World:
    """Stands in for the real window: a style word and an affinity, with switchable failure."""

    def __init__(self) -> None:
        self.style = 0
        self.affinity = winapi.WDA_NONE
        self.exclude_fails = False
        self.style_fails = False

    def install(self, mp: pytest.MonkeyPatch) -> None:
        mp.setattr(win, "hwnd_of", lambda widget: 4242)
        mp.setattr(winapi, "get_ex_style", lambda h: self.style)
        mp.setattr(winapi, "get_display_affinity", lambda h: self.affinity)

        def set_bits(h: int, *, add: int = 0, remove: int = 0) -> int:
            if self.style_fails:
                raise winapi.OverlayError("simulated: style change failed")
            self.style = (self.style | add) & ~remove
            return self.style

        def exclude(h: int) -> None:
            if self.exclude_fails:
                raise winapi.OverlayError("simulated failure")
            self.affinity = winapi.WDA_EXCLUDEFROMCAPTURE

        def topmost(h: int) -> None:
            self.style |= winapi.WS_EX_TOPMOST

        mp.setattr(winapi, "set_ex_style_bits", set_bits)
        mp.setattr(winapi, "exclude_from_capture", exclude)
        mp.setattr(winapi, "set_topmost", topmost)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    fake = _World()
    fake.install(monkeypatch)
    return fake


def _attach(
    cls: win.WindowClass, reasons: list[str] | None = None, can_take_focus: Any = None
) -> tuple[QWidget, win.OverlayGuard]:
    widget = QWidget()
    sink = reasons if reasons is not None else []
    return widget, win.attach(widget, cls, on_blocked=sink.append, can_take_focus=can_take_focus)


def test_inv11_passive_overlay_is_click_through_noactivate_excluded(app: QApplication, world: _World) -> None:
    widget, guard = _attach(win.WindowClass.PASSIVE)
    assert win.verify(widget, win.WindowClass.PASSIVE) == []
    assert world.style & winapi.WS_EX_TRANSPARENT
    assert world.style & winapi.WS_EX_NOACTIVATE
    assert world.style & winapi.WS_EX_TOPMOST
    assert world.affinity == winapi.WDA_EXCLUDEFROMCAPTURE
    assert guard.cls is win.WindowClass.PASSIVE


def test_inv3_interactive_window_is_never_click_through(app: QApplication, world: _World) -> None:
    world.style |= winapi.WS_EX_TRANSPARENT  # something set it by mistake
    _attach(win.WindowClass.INTERACTIVE)
    assert not world.style & winapi.WS_EX_TRANSPARENT  # Stop and Confirm must stay clickable
    assert world.style & winapi.WS_EX_NOACTIVATE


def test_inv11_attach_raises_when_exclusion_fails(app: QApplication, world: _World) -> None:
    world.exclude_fails = True
    shown: list[bool] = []
    widget = QWidget()
    widget.showEvent = lambda event: shown.append(True)  # type: ignore[method-assign]
    with pytest.raises(winapi.OverlayError):
        win.attach(widget, win.WindowClass.PASSIVE, on_blocked=lambda r: None)
    assert shown == []  # attach never reached a show


def test_inv11_attach_raises_if_exclusion_does_not_stick(
    app: QApplication, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call that says success while the readback says otherwise must still fail closed."""
    monkeypatch.setattr(winapi, "exclude_from_capture", lambda h: None)  # claims success, changes nothing
    with pytest.raises(winapi.OverlayError, match="not excluded"):
        _attach(win.WindowClass.PASSIVE)


def test_inv11_guard_repairs_a_recreated_window(app: QApplication, world: _World) -> None:
    _, guard = _attach(win.WindowClass.PASSIVE)
    world.affinity = winapi.WDA_NONE  # Qt re-created the native window; the new one has no exclusion
    world.style = 0
    assert guard.reverify() == []
    assert world.affinity == winapi.WDA_EXCLUDEFROMCAPTURE
    assert world.style & winapi.WS_EX_TRANSPARENT and world.style & winapi.WS_EX_TOPMOST


def test_inv2_guard_hides_first_then_tells_the_host_once_and_reports_why(
    app: QApplication, world: _World
) -> None:
    order: list[str] = []
    widget = QWidget()

    def on_blocked(reason: str) -> None:
        # A window that lost its capture exclusion must not stay up while host code runs.
        order.append(f"host_told(visible={widget.isVisible()})")

    guard = win.attach(widget, win.WindowClass.INTERACTIVE, on_blocked=on_blocked)
    signalled: list[str] = []
    guard.blocked.connect(signalled.append)
    widget.show()
    world.affinity = winapi.WDA_NONE
    world.exclude_fails = True
    assert guard.reverify() != []
    assert order == ["host_told(visible=False)"]  # exactly once, after the hide
    assert not widget.isVisible()
    assert signalled and "not excluded" in signalled[0]


def test_inv2_a_broken_host_callback_still_hides_the_window(app: QApplication, world: _World) -> None:
    widget = QWidget()

    def boom(reason: str) -> None:
        raise RuntimeError("host callback failed")

    guard = win.attach(widget, win.WindowClass.PASSIVE, on_blocked=boom)
    widget.show()
    world.affinity = winapi.WDA_NONE
    world.exclude_fails = True
    guard.reverify()
    assert not widget.isVisible()
    assert isinstance(guard.last_block_error, RuntimeError)


def test_inv11_guard_show_refuses_a_drifted_window(app: QApplication, world: _World) -> None:
    widget, guard = _attach(win.WindowClass.INTERACTIVE)
    world.affinity = winapi.WDA_NONE
    world.exclude_fails = True
    guard.show()
    assert not widget.isVisible()


def test_inv11_a_change_that_arrives_while_checking_is_not_dropped(app: QApplication, world: _World) -> None:
    _, guard = _attach(win.WindowClass.PASSIVE)
    calls: list[int] = []
    real = guard._check_once

    def check_once() -> list[str]:
        calls.append(1)
        if len(calls) == 1:
            guard.reverify()  # a second event lands in the middle of the first check
        return real()

    guard._check_once = check_once  # type: ignore[method-assign]
    guard.reverify()
    assert len(calls) == 2


def test_inv7_focus_is_refused_unless_the_host_says_no_agent_action_can_run(
    app: QApplication, world: _World
) -> None:
    idle = {"value": False}
    bar, guard = _attach(win.WindowClass.INTERACTIVE, can_take_focus=lambda: idle["value"])
    with pytest.raises(winapi.OverlayError, match="agent may act"):
        guard.allow_activation(True)
    assert world.style & winapi.WS_EX_NOACTIVATE and not guard.activation_allowed
    idle["value"] = True
    guard.allow_activation(True)
    assert not world.style & winapi.WS_EX_NOACTIVATE and guard.activation_allowed
    assert win.verify(bar, win.WindowClass.INTERACTIVE, activation_allowed=True) == []
    guard.allow_activation(False)
    assert world.style & winapi.WS_EX_NOACTIVATE


def test_inv7_no_host_predicate_means_no_focus_ever(app: QApplication, world: _World) -> None:
    _, guard = _attach(win.WindowClass.INTERACTIVE)  # can_take_focus not supplied
    with pytest.raises(winapi.OverlayError):
        guard.allow_activation(True)


def test_inv7_overlays_can_never_take_focus(app: QApplication, world: _World) -> None:
    _, guard = _attach(win.WindowClass.PASSIVE, can_take_focus=lambda: True)
    with pytest.raises(winapi.OverlayError, match="only interactive"):
        guard.allow_activation(True)


def test_inv7_focus_is_revoked_when_the_window_hides(app: QApplication, world: _World) -> None:
    bar, guard = _attach(win.WindowClass.INTERACTIVE, can_take_focus=lambda: True)
    guard.allow_activation(True)
    bar.show()
    bar.hide()
    app.processEvents()
    assert not guard.activation_allowed
    assert world.style & winapi.WS_EX_NOACTIVATE


def test_inv7_a_failed_activation_change_leaves_the_safe_state_and_blocks(
    app: QApplication, world: _World
) -> None:
    reasons: list[str] = []
    _, guard = _attach(win.WindowClass.INTERACTIVE, reasons, can_take_focus=lambda: True)
    world.style_fails = True
    with pytest.raises(winapi.OverlayError):
        guard.allow_activation(True)
    assert not guard.activation_allowed  # the flag does not move until the change is verified
    assert reasons  # and the host was told


def test_inv11_qt_flags_match_the_ui_checks(app: QApplication, world: _World) -> None:
    """The QA harness's window-class checks agree with what attach() applies."""
    from updraft_host.ui.qa.checks import check_interactive_chrome_flags, check_passive_overlay_flags

    passive, _ = _attach(win.WindowClass.PASSIVE)
    chrome, _ = _attach(win.WindowClass.INTERACTIVE)
    assert [f for f in check_passive_overlay_flags(passive) if f.severity == "error"] == []
    assert [f for f in check_interactive_chrome_flags(chrome) if f.severity == "error"] == []


def test_inv11_offscreen_window_without_a_real_handle_fails_closed(app: QApplication) -> None:
    """No fake world: on the offscreen platform there is no real HWND, so attach must refuse."""
    if app.platformName() != "offscreen":
        pytest.skip("only meaningful on the offscreen platform")
    with pytest.raises(winapi.OverlayError):
        win.attach(QWidget(), win.WindowClass.PASSIVE, on_blocked=lambda r: None)


@windows_only
def test_inv2_broken_callback_still_pauses(
    app: QApplication, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the host callback itself fails, the guard signals the guard process's pause event directly, so a
    hidden Stop button never leaves the agent running."""
    name = f"Local\\UpdraftPauseTest{os.getpid()}"
    monkeypatch.setattr(winapi, "PAUSE_EVENT_NAME", name)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    event = kernel32.CreateEventW(None, True, False, name)  # manual-reset, like the real one
    assert event

    def boom(reason: str) -> None:
        raise RuntimeError("host callback failed")

    try:
        widget = QWidget()  # the guard only holds a weak reference: the caller keeps the widget alive
        guard = win.attach(widget, win.WindowClass.INTERACTIVE, on_blocked=boom)
        assert kernel32.WaitForSingleObject(event, 0) != 0  # not paused yet (0 == signalled)
        world.affinity = winapi.WDA_NONE
        world.exclude_fails = True
        guard.reverify()
        assert kernel32.WaitForSingleObject(event, 0) == 0  # paused
        assert guard.paused_by_fallback
    finally:
        kernel32.CloseHandle(event)


@windows_only
def test_inv2_pause_fallback_returns_false_when_no_guard_event_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(winapi, "PAUSE_EVENT_NAME", f"Local\\UpdraftNoSuchEvent{os.getpid()}")
    assert winapi.set_pause_event() is False  # never creates an event, only signals the guard's


def test_inv11_blocking_runs_once_even_when_hiding_triggers_a_revoke(
    app: QApplication, world: _World
) -> None:
    told: list[str] = []
    bar, guard = _attach(win.WindowClass.INTERACTIVE, told, can_take_focus=lambda: True)
    guard.allow_activation(True)
    bar.show()
    world.affinity = winapi.WDA_NONE
    world.exclude_fails = True
    guard.reverify()
    app.processEvents()
    assert len(told) == 1  # the Hide event caused by blocking must not block again
    assert not guard.activation_allowed


def test_inv7_focus_is_revoked_when_the_host_resumes_the_agent(app: QApplication, world: _World) -> None:
    idle = {"value": True}
    _, guard = _attach(win.WindowClass.INTERACTIVE, can_take_focus=lambda: idle["value"])
    guard.allow_activation(True)
    idle["value"] = False  # the session resumed while the bar still had focus
    guard._watchdog.timeout.emit()
    assert not guard.activation_allowed
    assert world.style & winapi.WS_EX_NOACTIVATE


def test_inv7_focus_is_revoked_on_deactivate_and_after_the_timeout(app: QApplication, world: _World) -> None:
    from PySide6.QtCore import QEvent

    bar, guard = _attach(win.WindowClass.INTERACTIVE, can_take_focus=lambda: True)
    guard.allow_activation(True)
    QApplication.sendEvent(bar, QEvent(QEvent.Type.WindowDeactivate))
    assert not guard.activation_allowed
    guard.allow_activation(True)
    guard._revoke.timeout.emit()  # what the 30 s timer does
    assert not guard.activation_allowed
    assert world.style & winapi.WS_EX_NOACTIVATE


def test_inv11_watchdog_repairs_a_visible_window(app: QApplication, world: _World) -> None:
    widget, guard = _attach(win.WindowClass.PASSIVE)
    widget.show()
    world.affinity = winapi.WDA_NONE
    guard._watchdog.timeout.emit()
    assert world.affinity == winapi.WDA_EXCLUDEFROMCAPTURE


def test_inv11_a_window_that_keeps_changing_is_blocked_after_three_passes(
    app: QApplication, world: _World
) -> None:
    told: list[str] = []
    widget, guard = _attach(win.WindowClass.PASSIVE, told)
    real = guard._check_once

    def churn() -> list[str]:
        guard.reverify()  # something changes the window during every check
        return real()

    guard._check_once = churn  # type: ignore[method-assign]
    widget.show()
    guard.reverify()
    assert told and "keeps changing" in told[0]
    assert not widget.isVisible()


def test_inv11_process_audit_blocks_and_pauses_when_a_popup_cannot_be_excluded(
    app: QApplication, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    audit = win.ProcessWindowAudit(app, told.append)
    popup = QWidget()
    monkeypatch.setattr(winapi, "is_excluded_from_capture", lambda h: False)

    def refuse(h: int) -> None:
        raise winapi.OverlayError("simulated")

    monkeypatch.setattr(winapi, "exclude_from_capture", refuse)
    popup.show()
    app.processEvents()
    app.removeEventFilter(audit)
    assert told and "could not be excluded" in told[0]
    assert not popup.isVisible()


# ---- real windows in a subprocess ----------------------------------------------------------------------


def _selftest(*extra: str) -> dict[str, Any]:
    env = {**os.environ, "PYTHONPATH": str(HOST), "QT_QPA_PLATFORM": "windows"}
    proc = subprocess.run(  # noqa: S603 (fixed argv, our own module)
        [sys.executable, "-m", "updraft_host.overlay.selftest", *extra],
        capture_output=True, text=True, env=env, cwd=str(HOST), timeout=90, check=False,
    )  # fmt: skip
    line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else proc.stderr[-500:]
    assert proc.returncode == 0, line
    return json.loads(line)  # type: ignore[no-any-return]


@windows_only
def test_inv11_real_qt_windows_get_the_right_styles() -> None:
    static = _selftest()["static"]
    assert static["passive"]["problems"] == [] and static["interactive"]["problems"] == []
    assert static["repair"]["affinity_after"] == winapi.WDA_EXCLUDEFROMCAPTURE


@windows_only
def test_inv11_direct_show_of_a_broken_window_never_stays_visible() -> None:
    """The bypass path: exclusion lost, repair impossible, caller used widget.show() not guard.show().
    The native window must not remain visible and the host must have been told (real HWND)."""
    bypass = _selftest()["static"]["bypass"]
    assert bypass["visible_after"] is False
    assert bypass["host_told"] is True


@windows_only
def test_inv11_real_window_shown_without_attach_is_excluded_by_the_process_audit() -> None:
    assert _selftest()["static"]["audit"]["new_toplevel_excluded"] is True


@windows_only
def test_inv11_process_audit_popup_that_cannot_be_excluded_is_not_visible_on_the_real_window() -> None:
    audit = _selftest()["static"]["audit"]
    assert audit["fail_closed"] is True  # checked with IsWindowVisible, not Qt's isVisible


def test_inv7_a_raising_host_predicate_counts_as_no_and_never_kills_the_watchdog(
    app: QApplication, world: _World
) -> None:
    calls = {"n": 0}

    def predicate() -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            return True  # lets allow_activation succeed
        raise RuntimeError("host predicate is broken")

    widget, guard = _attach(win.WindowClass.INTERACTIVE, can_take_focus=predicate)
    guard.allow_activation(True)
    widget.show()
    world.affinity = winapi.WDA_NONE  # the exclusion check must still run on the same tick
    guard._watchdog.timeout.emit()
    assert not guard.activation_allowed  # revoked
    assert world.affinity == winapi.WDA_EXCLUDEFROMCAPTURE  # and the watchdog still repaired the window


@windows_only
def test_inv7_real_window_focus_rules() -> None:
    focus = _selftest()["static"]["focus"]
    assert all(focus.values()), focus


@functools.cache
def _shell_result() -> dict[str, Any]:
    return _selftest("--shell")["shell"]  # type: ignore[no-any-return]


@windows_only
def test_inv11_real_bar_and_pill_built_through_the_shell_are_excluded_and_visible() -> None:
    shell = _shell_result()
    assert shell["bar"]["problems"] == [] and shell["bar"]["visible"]
    assert shell["pill"]["problems"] == [] and shell["pill"]["visible"]
    assert shell["pill"]["audit_unexcluded"] == []  # nothing visible in this process is un-excluded


@windows_only
def test_inv7_showing_the_real_bar_does_not_take_the_foreground() -> None:
    assert _shell_result()["bar"]["not_foreground"] is True


@windows_only
def test_inv5_an_agent_click_on_the_real_bar_or_pill_is_refused_and_overlays_are_not_mistaken() -> None:
    shell = _shell_result()
    assert shell["bar"]["agent_click_refused"] == "own_window_target"
    assert shell["pill"]["agent_click_refused"] == "own_window_target"
    assert shell["passive"]["hit"] is None  # the OS skips click-through windows
    assert shell["passive"]["refusal"] == "no_target_window"  # so it is never mistaken for a clickable one


@windows_only
def test_inv5_real_confirm_is_delivered_once_after_focus_is_gone() -> None:
    confirm = _shell_result()["confirm"]
    assert confirm["confirmed"] == ["r1"] and confirm["cancelled"] == []
    assert confirm["pill_hidden"] and confirm["running_again"] and confirm["focus_open"] is False


@windows_only
def test_inv3_real_stop_click_signals_the_pause_event_once() -> None:
    assert _shell_result()["stop"] == {"pause_signals": 1, "paused": True}


@pytest.mark.desktop
@pytest.mark.skipif(not os.environ.get("UPDRAFT_DESKTOP"), reason="flashes squares; set UPDRAFT_DESKTOP=1")
def test_inv11_overlay_and_chrome_are_invisible_to_the_capture_pipeline() -> None:
    """T10. Magenta overlay and yellow chrome (both excluded) must be absent from WGC frames inside their own
    rectangles while a cyan normal window is present; with the exclusion off both must appear (so the
    detector is not blind). The process's own audit must list only the cyan control."""
    cap = _selftest("--capture")["capture"]
    area = cap["excluded"]["cyan"]
    assert area >= 1000
    assert cap["excluded"]["magenta"] <= 5 and cap["excluded"]["yellow"] <= 5
    assert cap["control_not_excluded"]["magenta"] >= 0.9 * area
    assert cap["control_not_excluded"]["yellow"] >= 0.9 * area
    assert len(cap["audit_unexcluded"]) == 1


@windows_only
def test_inv3_real_bar_survives_wm_close_and_is_reachable() -> None:
    stop_button = _shell_result()["stop_button"]
    assert stop_button["survived_wm_close"] is True and stop_button["reachable_at_start"] is True
    assert stop_button["gate_refuses"] == "shell_not_running"


@windows_only
@pytest.mark.parametrize(
    "attack",
    [
        "hidden_from_outside",
        "moved_off_screen",
        "shrunk_to_nothing",
        "disabled",
        "clipped_to_nothing",
        "made_invisible",
        "minimised",
        "covered_by_another_window",
        "covered_by_a_click_through_window",
        "partly_covered_with_a_gap_at_the_centre",
        "stop_button_pushed_off_the_screen_edge",
        "colour_key_makes_it_see_through",
    ],
)
def test_inv3_a_real_stop_button_made_unusable_by_another_process_pauses_the_session(attack: str) -> None:
    """Done to the real window with plain Win32 calls: the session pauses, and the shell then recovers."""
    result = _shell_result()["attacks"][attack]
    assert result == {"paused": True, "recovered": True}, result


def test_inv11_the_guard_does_not_keep_its_widget_alive(app: QApplication, world: _World) -> None:
    """A strong reference would make a cycle and let the garbage collector destroy windows mid-call."""
    import gc
    import weakref

    widget, guard = _attach(win.WindowClass.PASSIVE)
    ref = weakref.ref(widget)
    del widget
    gc.collect()
    assert ref() is None
    del guard


def test_inv11_a_lost_widget_wrapper_hides_the_window_and_tells_the_host(
    app: QApplication, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If an owner drops the Python wrapper while the window lives on, nothing can be checked any more:
    the guard hides the window at Win32 level, tells the host once, and stops its watchdog."""
    told: list[str] = []
    hidden: list[int] = []
    widget = QWidget()
    guard = win.attach(widget, win.WindowClass.INTERACTIVE, on_blocked=told.append)
    monkeypatch.setattr(winapi, "is_window_visible", lambda h: True)
    monkeypatch.setattr(winapi, "hide_window", hidden.append)
    monkeypatch.setattr(guard, "_widget_ref", lambda: None)  # the wrapper is gone
    guard._on_watchdog()
    guard._on_watchdog()
    assert len(told) == 1  # reported once, never silent
    assert hidden and not guard._watchdog.isActive()


@windows_only
def test_inv3_monitorinfo_matches_the_64_bit_layout() -> None:
    assert ctypes.sizeof(winapi.MONITORINFO) == 40  # cbSize + two RECTs + dwFlags
