"""The companion cursor in the shell (ADR 0012, stage R4), on the fake Win32 window world.

The safety rules come first: the cursor goes through ``attach`` as a PASSIVE window (INV-11), is click-through
and never active, never counts as a window that can take focus (INV-7), is re-verified with the other windows,
and cannot make Stop unreachable (INV-3) or be what the dispatch gate sees as a click target. Then the feel:
it follows what the bar shows."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from conftest import World
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication
from updraft_host.input.gate import DispatchGate, DispatchRefused
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win
from updraft_host.shell import Activity, OverlayShell, ShellError
from updraft_host.ui.command_bar import BarState
from updraft_host.ui.cursor import CursorState
from updraft_host.ui.placement import Area
from updraft_host.ui.state import UiState

SCREEN = QRect(0, 0, 1280, 720)


class Calls:
    def __init__(self) -> None:
        self.paused = 0
        self.blocked: list[str] = []

    def set_pause(self) -> bool:
        self.paused += 1
        return True


@pytest.fixture
def calls() -> Calls:
    return Calls()


@pytest.fixture
def new_shell(app: QApplication, world: World, calls: Calls) -> Iterator[Callable[[], OverlayShell]]:
    from updraft_host.ui.qa.matrix import ensure_fonts

    ensure_fonts()
    made: list[OverlayShell] = []

    def build() -> OverlayShell:
        shell = OverlayShell(
            app,
            on_blocked=calls.blocked.append,
            set_pause=calls.set_pause,
            ui_state=UiState.load(),
            areas=lambda: [Area("A", QRect(SCREEN))],
        )
        shell.cursor._animations = lambda: False  # type: ignore[method-assign]  # jump: no timers to wait for
        made.append(shell)
        return shell

    yield build
    for shell in made:
        shell.close()
    app.processEvents()


@pytest.fixture
def shell(new_shell: Callable[[], OverlayShell]) -> OverlayShell:
    return new_shell()


# ---- INV-11: through attach, passive, excluded ---------------------------------------------------------


def test_inv11_the_cursor_is_built_through_attach_as_a_passive_window(
    app: QApplication, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, win.WindowClass]] = []
    real = win.attach

    def spy(widget: object, cls: win.WindowClass, **kw: object) -> win.OverlayGuard:
        seen.append((type(widget).__name__, cls))
        return real(widget, cls, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(win, "attach", spy)
    shell = OverlayShell(
        app, on_blocked=calls.blocked.append, set_pause=calls.set_pause, ui_state=UiState.load()
    )
    try:
        assert ("CompanionCursor", win.WindowClass.PASSIVE) in seen
        assert shell.cursor_guard.cls is win.WindowClass.PASSIVE
    finally:
        shell.close()


def test_inv11_the_cursor_is_click_through_never_active_and_excluded(
    shell: OverlayShell, world: World
) -> None:
    style = world.style_of(shell.cursor)
    for bit in (
        winapi.WS_EX_TRANSPARENT,  # clicks go to the app below
        winapi.WS_EX_NOACTIVATE,  # never takes the keyboard
        winapi.WS_EX_TOOLWINDOW,
        winapi.WS_EX_LAYERED,
        winapi.WS_EX_TOPMOST,
    ):
        assert style & bit
    assert world.affinity[world.handle(shell.cursor)] == winapi.WDA_EXCLUDEFROMCAPTURE
    assert win.verify(shell.cursor, win.WindowClass.PASSIVE) == []


def test_inv11_no_shell_when_the_cursor_cannot_be_made_capture_safe(
    app: QApplication, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = win.attach

    def fail_for_passive(widget: object, cls: win.WindowClass, **kw: object) -> win.OverlayGuard:
        if cls is win.WindowClass.PASSIVE:
            raise winapi.OverlayError("simulated: the cursor window could not be excluded")
        return real(widget, cls, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(win, "attach", fail_for_passive)
    with pytest.raises(winapi.OverlayError):
        OverlayShell(app, on_blocked=calls.blocked.append, set_pause=calls.set_pause, ui_state=UiState.load())


def test_inv11_a_cursor_that_loses_its_exclusion_is_hidden_and_the_session_pauses(
    shell: OverlayShell, world: World, calls: Calls
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(300, 300, 0)
    assert shell.cursor.isVisible()
    world.break_exclusion(shell.cursor)
    shell.cursor_guard.reverify()
    assert not shell.cursor.isVisible()
    assert calls.blocked and calls.paused >= 1 and shell.activity is Activity.PAUSED


def test_inv11_reverify_covers_the_cursor_with_the_other_windows(shell: OverlayShell, world: World) -> None:
    shell.show_bar()
    assert shell.reverify() == []
    world.break_exclusion(shell.cursor)
    problems = shell.reverify()
    assert problems and any("not excluded" in p for p in problems)


def test_inv11_recover_refuses_while_the_cursor_is_still_not_excluded(
    shell: OverlayShell, world: World
) -> None:
    shell.show_bar()
    shell.start_session()
    world.break_exclusion(shell.cursor)
    shell.cursor_guard.reverify()  # blocks the session
    assert shell.is_blocked
    with pytest.raises(ShellError, match="not safe"):
        shell.recover()
    assert not shell.cursor.isVisible()


def test_inv11_no_session_starts_while_the_cursor_cannot_be_verified(
    shell: OverlayShell, world: World
) -> None:
    shell.show_bar()
    world.break_exclusion(shell.cursor)
    with pytest.raises(ShellError, match="not safe"):
        shell.start_session()
    assert shell.activity is not Activity.RUNNING


# ---- INV-7: no focus, never a click target -------------------------------------------------------------


def test_inv7_the_cursor_never_counts_as_a_window_that_can_take_focus(
    shell: OverlayShell, app: QApplication
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(200, 200, 0)
    assert shell.cursor.isVisible()
    assert not shell.cursor_guard.activation_allowed and not shell.overlay_can_take_focus()
    with pytest.raises(winapi.OverlayError):
        shell.cursor_guard.allow_activation(True)  # a passive window has no keyboard mode at all
    assert QApplication.focusWidget() is not shell.cursor and not shell.cursor.hasFocus()


def test_inv7_a_visible_cursor_does_not_make_the_gate_refuse_or_accept_anything_new(
    shell: OverlayShell,
) -> None:
    """The gate asks the OS who is under the target. A click-through window is skipped by the OS, so the
    cursor is never reported; and the gate's own answers do not depend on the cursor at all."""
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(200, 200, 0)
    own = 4242
    gate = DispatchGate(
        shell.overlay_can_take_focus,
        shell.agent_may_act,
        pause_state=lambda: False,
        foreground_pid=lambda: 1,
        window_at=lambda x, y: own if (x, y) == (10, 10) else 7,  # (10, 10): one of our own windows
        own_pid=lambda: own,
    )
    gate.check("pointer", (200, 200))  # on the app below, where the cursor is drawn: fine
    with pytest.raises(DispatchRefused) as refused:
        gate.check("pointer", (10, 10))
    assert refused.value.code == "own_window_target"  # still refused for our real windows


# ---- INV-3: Stop stays reachable -----------------------------------------------------------------------


def test_inv3_the_cursor_flying_over_stop_is_not_a_reason_to_pause(
    shell: OverlayShell, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.start_session()
    cursor_covers = winapi.covers_message(world.handle(shell.cursor))
    monkeypatch.setattr(winapi, "window_reachable", lambda h, rect: [cursor_covers])
    monkeypatch.setattr(type(shell.cursor), "is_gliding", property(lambda self: True))  # on its way
    assert shell.stop_problems() == []
    shell._check_bar_visible()  # the 500 ms watch
    assert calls.blocked == [] and shell.activity is Activity.RUNNING


def test_inv3_a_cursor_that_has_arrived_over_stop_is_put_away_not_excused(
    shell: OverlayShell, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.start_session()
    cursor_covers = winapi.covers_message(world.handle(shell.cursor))
    covering = [cursor_covers]
    monkeypatch.setattr(winapi, "window_reachable", lambda h, rect: list(covering))
    shell.cursor.glide_to(300, 300, 0)  # arrived, sitting still
    assert not shell.cursor.is_gliding
    covering[:] = []  # once it is hidden nothing covers Stop any more
    original = shell.cursor.hide_now
    hidden: list[bool] = []
    monkeypatch.setattr(shell.cursor, "hide_now", lambda: (hidden.append(True), original())[1])
    covering[:] = [cursor_covers]
    monkeypatch.setattr(
        shell.cursor, "hide_now", lambda: (hidden.append(True), covering.clear(), original())[2]
    )
    assert shell.stop_problems() == [] and hidden == [True]


def test_inv3_any_other_window_over_stop_still_counts(
    shell: OverlayShell, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.start_session()
    other = winapi.covers_message(world.handle(shell.cursor) + 77)
    monkeypatch.setattr(
        winapi, "window_reachable", lambda h, rect: [other, "another window is at the Stop button"]
    )
    assert shell.stop_problems() == [other, "another window is at the Stop button"]
    shell._check_bar_visible()
    assert calls.blocked and shell.activity is Activity.PAUSED


def test_inv3_stop_works_on_the_panel_and_on_the_orb_with_the_cursor_up(
    shell: OverlayShell, calls: Calls
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(600, 400, 0)
    assert shell.stop_problems() == []
    shell.bar.minimize.click()
    assert shell.is_collapsed and shell.stop_problems() == []
    shell.orb.stop.click()
    assert calls.paused == 1 and shell.activity is Activity.PAUSED
    assert shell.cursor.isVisible() or shell.cursor.state is CursorState.PAUSED


def test_inv3_the_cursor_does_not_change_which_face_hosts_stop(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(5, 5, 0)
    assert not shell.is_collapsed and shell.bar.isVisible() and not shell.orb.isVisible()
    shell.collapse()
    assert shell.is_collapsed and shell.orb.isVisible() and not shell.bar.isVisible()
    shell.expand()
    assert not shell.is_collapsed and shell.bar.isVisible()


# ---- it follows what the bar shows ---------------------------------------------------------------------


def test_the_cursor_is_hidden_until_the_agent_has_somewhere_to_point(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    assert shell.cursor.state is CursorState.WORKING and not shell.cursor.isVisible()
    shell.cursor.glide_to(640, 360, 0)
    assert shell.cursor.isVisible() and shell.cursor.position == (640, 360)


def test_the_cursor_shows_working_paused_and_idle_like_the_bar(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(640, 360, 0)
    assert shell.cursor.state is CursorState.WORKING
    shell.bar.set_state(BarState.AWAITING_REVIEW)
    assert shell.cursor.state is CursorState.PAUSED
    shell.pause()
    assert shell.cursor.state is CursorState.PAUSED
    shell.end_session()
    assert shell.cursor.state is CursorState.IDLE and shell.cursor.position is None


def test_the_cursor_shows_done_and_error(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(100, 100, 0)
    shell.bar.set_state(BarState.DONE)
    assert shell.cursor.state is CursorState.DONE
    shell.bar.set_state(BarState.ERROR)
    assert shell.cursor.state is CursorState.ERROR


def test_a_blocked_shell_keeps_the_cursor_away_until_it_recovers(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(300, 300, 0)
    shell.bar.hide()  # by anything: another process, a bug
    assert shell.is_blocked and not shell.cursor.isVisible()
    shell.cursor.glide_to(320, 320, 0)
    shell.cursor.set_state(CursorState.WORKING)
    assert not shell.cursor.isVisible()  # a block is not a place to draw
    shell.recover()
    assert shell.cursor.enabled
    shell.cursor.glide_to(330, 330, 0)
    assert shell.cursor.isVisible()


def test_closing_the_shell_hides_the_cursor_for_good(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.cursor.glide_to(300, 300, 0)
    shell.close()
    assert not shell.cursor.isVisible() and not shell.cursor.enabled
    shell.cursor.glide_to(310, 310, 0)
    assert not shell.cursor.isVisible()


def test_the_cursor_ignores_mouse_events_in_qt_too(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.cursor.glide_to(300, 300, 0)
    assert shell.cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert shell.cursor.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert shell.cursor.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert shell.cursor.focusPolicy() == Qt.FocusPolicy.NoFocus
