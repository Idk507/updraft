"""The orb and the movable panel (ADR 0012, stage R2), on the fake Win32 window world of the shell tests.

The safety rules come first: Stop must be on a surface the user can click at every moment (INV-3), the orb
goes through the overlay guard like every other window (INV-11) and never takes the keyboard (INV-7), and a
review card is never hidden by what it belongs to (INV-5). Then the feel: the orb drags, snaps to an edge and
is where it was after a restart; the panel opens where it was left instead of re-centring.

Screens are injected (``areas``), so these tests do not depend on the machine they run on, and the position
file is always a throwaway path (see conftest)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import World
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win
from updraft_host.shell import Activity, OverlayShell
from updraft_host.ui import command_bar
from updraft_host.ui.command_bar import BarState
from updraft_host.ui.orb import SIZE as ORB_SIZE
from updraft_host.ui.placement import Area
from updraft_host.ui.state import OrbPlace, PanelPlace, UiState

SCREEN = QRect(0, 0, 1280, 720)


class Calls:
    def __init__(self) -> None:
        self.paused = 0
        self.stops = 0
        self.blocked: list[str] = []
        self.cancelled: list[tuple[str, str]] = []

    def set_pause(self) -> bool:
        self.paused += 1
        return True


@pytest.fixture
def calls() -> Calls:
    return Calls()


@pytest.fixture
def monitors() -> list[Area]:
    """The screens the shell sees. A test changes this list to change the monitor layout."""
    return [Area("A", QRect(SCREEN))]


@pytest.fixture
def new_shell(
    app: QApplication, world: World, calls: Calls, monitors: list[Area]
) -> Iterator[Callable[[], OverlayShell]]:
    from updraft_host.ui.qa.matrix import ensure_fonts

    ensure_fonts()  # before any widget exists: sizes follow real glyph widths, and offscreen has no fonts
    made: list[OverlayShell] = []

    def build() -> OverlayShell:
        shell = OverlayShell(
            app,
            on_blocked=calls.blocked.append,
            set_pause=calls.set_pause,
            ui_state=UiState.load(),  # the throwaway file from conftest
            areas=lambda: list(monitors),
        )
        shell.stop_requested.connect(lambda: setattr(calls, "stops", calls.stops + 1))
        shell.review_cancelled.connect(lambda i, r: calls.cancelled.append((i, r)))
        made.append(shell)
        return shell

    yield build
    for shell in made:
        shell.close()
    app.processEvents()


@pytest.fixture
def shell(new_shell: Callable[[], OverlayShell]) -> OverlayShell:
    return new_shell()


def _event(kind: QEvent.Type, local: QPoint, where: QPoint) -> QMouseEvent:
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    return QMouseEvent(kind, QPointF(local), QPointF(where), button, held, Qt.KeyboardModifier.NoModifier)


def drag(widget: QWidget, start: QPoint, to_global: QPoint) -> None:
    """Press at ``start`` (in the widget), move the pointer to ``to_global`` in two steps, release. The
    pointer positions are fixed up front, as a real pointer's are."""
    here = widget.mapToGlobal(start)
    halfway = here + (to_global - here) / 2
    for kind, where in (
        (QEvent.Type.MouseButtonPress, here),
        (QEvent.Type.MouseMove, halfway),
        (QEvent.Type.MouseMove, to_global),
        (QEvent.Type.MouseButtonRelease, to_global),
    ):
        QApplication.sendEvent(widget, _event(kind, widget.mapFromGlobal(where), where))


def click(widget: QWidget, at: QPoint) -> None:
    where = widget.mapToGlobal(at)
    QApplication.sendEvent(widget, _event(QEvent.Type.MouseButtonPress, at, where))
    QApplication.sendEvent(widget, _event(QEvent.Type.MouseButtonRelease, at, where))


def disc_rect(shell: OverlayShell) -> QRect:
    return QRect(shell.orb.pos() + shell.orb.disc_offset(), QSize(ORB_SIZE, ORB_SIZE))


def centre_of_disc(shell: OverlayShell) -> QPoint:
    return QPoint(ORB_SIZE // 2, ORB_SIZE // 2)


# ---- INV-3: Stop is always on a surface the user can click -----------------------------------------------


def test_minimise_leaves_a_visible_orb(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    assert not shell.bar.isVisible()
    assert shell.orb.isVisible() and shell.orb_visible() and shell.is_collapsed
    assert shell.orb.disc.accessibleName().startswith("Updraft")


def test_inv3_stop_stays_on_the_orb_while_the_agent_can_act(shell: OverlayShell, calls: Calls) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    assert shell.orb.isVisible() and shell.orb.stop.isVisible() and shell.orb.stop.isEnabled()
    assert shell.stop_problems() == []
    assert shell.activity is Activity.RUNNING  # collapsing is not a pause
    shell.orb.stop.click()
    assert calls.paused == 1 and calls.stops == 1 and shell.activity is Activity.PAUSED


def test_inv3_the_orb_is_up_and_checked_before_the_panel_goes(
    shell: OverlayShell, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is no moment in the switch where neither face is on screen."""
    shell.show_bar()
    shell.start_session()
    seen: list[tuple[bool, bool]] = []
    real_hide = shell.bar.hide

    def spy() -> None:
        seen.append((shell.orb.isVisible(), shell.orb.stop.isVisible()))
        real_hide()

    monkeypatch.setattr(shell.bar, "hide", spy)
    assert shell.collapse()
    assert seen == [(True, True)]


def test_inv3_the_panel_stays_when_the_orbs_stop_cannot_be_reached(
    shell: OverlayShell, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.start_session()
    orb_handle = world.handle(shell.orb)
    real = winapi.window_reachable
    monkeypatch.setattr(
        winapi,
        "window_reachable",
        lambda h, rect: ["another window is at the Stop button"] if h == orb_handle else real(h, rect),
    )
    shell.bar.minimize.click()
    assert shell.bar.isVisible() and not shell.orb.isVisible() and not shell.is_collapsed
    assert (
        shell.activity is Activity.RUNNING and calls.blocked == []
    )  # nothing changed: Stop is still on the panel


def test_inv3_a_session_can_start_from_the_orb(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    shell.start_session()
    assert shell.activity is Activity.RUNNING and shell.orb.stop.isVisible()
    assert shell.stop_problems() == []


def test_inv3_no_session_starts_while_the_orbs_stop_cannot_be_clicked(
    shell: OverlayShell, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    monkeypatch.setattr(winapi, "window_reachable", lambda h, rect: ["nearly transparent (alpha 0)"])
    with pytest.raises(Exception, match="not reachable"):
        shell.start_session()
    assert shell.activity is Activity.IDLE


def test_inv3_an_orb_that_goes_away_while_the_agent_acts_pauses_the_session(
    shell: OverlayShell, calls: Calls
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    shell.orb.hide()  # by anything: another process, a bug
    assert calls.blocked == ["the orb was hidden while the agent may act"]
    assert calls.paused == 1 and shell.activity is Activity.PAUSED


def test_inv3_the_watch_reads_the_orb_while_collapsed(
    shell: OverlayShell, calls: Calls, world: World
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    real = winapi.window_reachable
    mp = pytest.MonkeyPatch()
    try:
        orb_handle = world.handle(shell.orb)
        mp.setattr(
            winapi, "window_reachable", lambda h, rect: ["not visible"] if h == orb_handle else real(h, rect)
        )
        shell._check_bar_visible()
    finally:
        mp.undo()
    assert calls.blocked and "not visible" in calls.blocked[0] and shell.activity is Activity.PAUSED


def test_inv3_wm_close_cannot_remove_the_orb(shell: OverlayShell, app: QApplication) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    shell.orb.close()  # what WM_CLOSE becomes
    app.processEvents()
    assert shell.orb.isVisible() and shell.activity is Activity.RUNNING


def test_inv3_expanding_again_brings_back_the_panel_with_its_stop(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    shell.show_bar()
    assert shell.bar.isVisible() and not shell.orb.isVisible() and not shell.is_collapsed
    assert shell.stop_problems() == [] and shell.activity is Activity.RUNNING


def test_inv3_a_blocked_shell_cannot_collapse(shell: OverlayShell, world: World) -> None:
    shell.show_bar()
    world.break_exclusion(shell.orb)
    assert shell.collapse() is False  # the orb will not verify: the panel stays
    assert shell.bar.isVisible() and not shell.orb.isVisible()


def test_inv3_stop_shows_on_the_orb_only_when_there_is_something_to_stop(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    assert not shell.orb.stop.isVisible()  # idle: nothing to stop, and the orb stays small
    shell.bar.set_state(BarState.LISTENING)
    assert shell.orb.stop.isVisible() and shell.orb.state is BarState.LISTENING
    shell.bar.set_state(BarState.IDLE)
    assert not shell.orb.stop.isVisible()


def test_stop_appearing_does_not_move_the_orb(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    before = disc_rect(shell)
    shell.bar.set_state(BarState.ACTING)
    assert shell.orb.stop.isVisible() and disc_rect(shell) == before
    shell.orb.set_stop_side("left")
    assert disc_rect(shell) == before


# ---- INV-11 and INV-7: the orb is an overlay like the rest -----------------------------------------------


def test_inv11_the_orb_is_built_through_attach_and_verified(shell: OverlayShell, world: World) -> None:
    style = world.style_of(shell.orb)
    assert style & winapi.WS_EX_NOACTIVATE and style & winapi.WS_EX_TOPMOST
    assert not style & winapi.WS_EX_TRANSPARENT  # the orb and its Stop must be clickable
    assert world.affinity[world.handle(shell.orb)] == winapi.WDA_EXCLUDEFROMCAPTURE
    assert win.verify(shell.orb, win.WindowClass.INTERACTIVE) == []


def test_inv11_no_shell_when_the_orb_cannot_be_excluded(
    app: QApplication, world: World, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    attached: list[QWidget] = []
    real = win.attach

    def attach(widget: QWidget, cls: win.WindowClass, **kw: object) -> win.OverlayGuard:
        attached.append(widget)
        if len(attached) == 2:  # the orb is the second window built
            world.exclude_fails = True
        return real(widget, cls, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(win, "attach", attach)
    with pytest.raises(winapi.OverlayError):
        OverlayShell(app, on_blocked=calls.blocked.append, set_pause=calls.set_pause)


def test_inv11_an_orb_that_loses_its_exclusion_is_hidden_and_the_session_pauses(
    shell: OverlayShell, world: World, calls: Calls
) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    world.break_exclusion(shell.orb)
    shell.orb_guard.reverify()
    assert not shell.orb.isVisible() and calls.blocked and shell.activity is Activity.PAUSED


def test_inv11_the_orb_is_part_of_the_process_audit(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    assert win.find_unexcluded_windows() == []


def test_inv7_the_orb_never_takes_the_keyboard(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    with pytest.raises(winapi.OverlayError):
        shell.orb_guard.allow_activation(True)
    handle = shell.orb.windowHandle()
    assert handle.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not shell.orb_guard.activation_allowed and not shell.overlay_can_take_focus()
    shell.start_session()
    assert not shell.overlay_can_take_focus()


def test_inv7_the_panel_cannot_be_typed_in_after_it_was_folded_away_and_opened_while_running(
    shell: OverlayShell,
) -> None:
    from updraft_host.shell import ShellError

    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    shell.show_bar()
    with pytest.raises(ShellError, match="may act"):
        shell.focus_bar()


# ---- INV-5: the review card is never hidden by the orb or the panel --------------------------------------


@pytest.mark.parametrize("collapsed", [False, True])
def test_inv5_the_review_card_appears_next_to_the_orb_or_panel_never_under_it(
    shell: OverlayShell, collapsed: bool
) -> None:
    shell.show_bar()
    shell.start_session()
    if collapsed:
        shell.bar.minimize.click()
    shell.request_review("Delete the file report.docx", "a1", 5)
    pill = shell._pill
    assert pill is not None and pill.isVisible()
    host = shell.orb if collapsed else shell.bar
    assert not pill.geometry().intersects(host.geometry())
    assert SCREEN.contains(pill.geometry())


def test_inv5_the_card_follows_the_panel_when_it_is_dragged(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.request_review("Delete the file report.docx", "a1", 5)
    pill = shell._pill
    assert pill is not None
    before = pill.pos()
    drag(shell.bar, QPoint(200, 8), shell.bar.mapToGlobal(QPoint(200, 8)) + QPoint(-120, -90))
    assert pill.pos() != before
    assert not pill.geometry().intersects(shell.bar.geometry()) and SCREEN.contains(pill.geometry())


# ---- the orb: drag, snap, remember -----------------------------------------------------------------------


def test_the_orb_first_appears_on_the_right_edge(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    rect = disc_rect(shell)
    assert SCREEN.contains(shell.orb.geometry())
    assert SCREEN.right() - rect.right() <= 8  # on the right edge


def test_a_click_on_the_orb_opens_the_panel_and_a_drag_does_not(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    start = disc_rect(shell).topLeft()
    drag(
        shell.orb.disc,
        centre_of_disc(shell),
        shell.orb.disc.mapToGlobal(centre_of_disc(shell)) + QPoint(-300, 60),
    )
    assert shell.orb.isVisible() and not shell.bar.isVisible()  # dropped, not opened
    assert disc_rect(shell).topLeft() != start
    click(shell.orb.disc, centre_of_disc(shell))
    assert shell.bar.isVisible() and not shell.orb.isVisible()


def test_a_press_on_the_corner_outside_the_disc_is_not_a_click(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    click(shell.orb.disc, QPoint(1, 1))  # the transparent corner of the round disc
    assert shell.orb.isVisible() and not shell.bar.isVisible()


def test_the_orb_snaps_to_the_nearest_screen_edge_when_released(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.bar.minimize.click()
    target = QPoint(150, 300)  # nearest to the left edge
    drag(shell.orb.disc, centre_of_disc(shell), target)
    rect = disc_rect(shell)
    assert rect.left() <= 8 and 0 <= rect.top() and rect.bottom() <= SCREEN.bottom()
    drag(shell.orb.disc, centre_of_disc(shell), QPoint(600, 700))  # nearest to the bottom edge
    rect = disc_rect(shell)
    assert SCREEN.bottom() - rect.bottom() <= 8


def test_the_orb_cannot_be_dragged_off_screen(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    drag(shell.orb.disc, centre_of_disc(shell), QPoint(-500, -500))
    assert SCREEN.contains(shell.orb.geometry())
    assert shell.stop_problems() == []


def test_orb_position_survives_restart(new_shell: Callable[[], OverlayShell], ui_state_file: Path) -> None:
    first = new_shell()
    first.show_bar()
    first.bar.minimize.click()
    drag(first.orb.disc, centre_of_disc(first), QPoint(400, 12))  # the top edge
    placed = disc_rect(first)
    assert placed.top() <= 8
    first.close()
    assert ui_state_file.exists()

    second = new_shell()  # a new process: reads the file
    second.show_orb()
    assert disc_rect(second) == placed
    assert second.orb.isVisible()


def test_orb_state_file_is_never_the_real_home_folder(ui_state_file: Path) -> None:
    assert str(ui_state_file).startswith(str(Path(ui_state_file).anchor))
    assert "ui-state" in str(ui_state_file)
    assert ui_state_file != Path.home() / ".updraft" / "ui.json"


def test_the_orb_stays_on_screen_when_the_monitor_layout_changes(
    shell: OverlayShell, monitors: list[Area]
) -> None:
    shell.show_bar()
    shell.start_session()  # Stop is on the orb, so there is something to keep reachable
    shell.bar.minimize.click()
    assert SCREEN.contains(shell.orb.geometry())
    monitors[:] = [Area("A", QRect(0, 0, 800, 480))]  # a smaller resolution
    shell._reclamp()
    assert QRect(0, 0, 800, 480).contains(shell.orb.geometry())
    # The screen it was on is unplugged: it moves to the screen that is left.
    shell.ui_state.orb = OrbPlace("right", 0.5, "gone")
    monitors[:] = [Area("B", QRect(1920, 0, 1000, 600))]
    shell._reclamp()
    assert QRect(1920, 0, 1000, 600).contains(shell.orb.geometry())
    assert shell.stop_problems() == []


def test_the_orb_opens_stop_towards_the_middle_of_the_screen(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    shell.bar.minimize.click()
    assert (
        shell.orb.stop.geometry().right() < shell.orb.disc.geometry().left()
    )  # right edge: Stop on the left
    assert SCREEN.contains(shell.orb.geometry())


# ---- the panel: movable, remembered, not re-centred, clamped ---------------------------------------------


def test_the_panel_opens_next_to_the_orb_not_at_the_top_centre(shell: OverlayShell) -> None:
    shell.show_bar()
    rect = shell.bar.geometry()
    assert SCREEN.contains(rect)
    assert rect.center().x() > SCREEN.center().x()  # the orb is on the right, so the panel is too
    assert rect.width() <= 480 and rect.height() < SCREEN.height() // 2  # compact


def test_panel_is_not_recentred_when_shown_again(shell: OverlayShell) -> None:
    shell.show_bar()
    drag(shell.bar, QPoint(200, 8), QPoint(300, 400))
    left_at = shell.bar.pos()
    shell.bar.minimize.click()
    shell.show_bar()
    assert shell.bar.pos() == left_at
    shell.hide_bar()
    shell.show_bar()
    assert shell.bar.pos() == left_at


def test_panel_opens_in_the_same_place_every_time_even_if_nobody_dragged_it(shell: OverlayShell) -> None:
    shell.show_bar()
    first = shell.bar.pos()
    shell.bar.minimize.click()
    shell.show_bar()
    assert shell.bar.pos() == first


def test_panel_position_survives_restart(new_shell: Callable[[], OverlayShell]) -> None:
    first = new_shell()
    first.show_bar()
    drag(first.bar, QPoint(200, 8), QPoint(250, 380))
    placed = first.bar.pos()
    first.close()
    second = new_shell()
    second.show_bar()
    assert second.bar.pos() == placed


def test_the_panel_is_clamped_to_the_screen_while_dragged(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    drag(shell.bar, QPoint(200, 8), QPoint(5000, 5000))
    assert SCREEN.contains(shell.bar.geometry())
    drag(shell.bar, QPoint(200, 8), QPoint(-5000, -5000))
    assert SCREEN.contains(shell.bar.geometry())
    assert shell.stop_problems() == []


def test_a_saved_panel_position_off_screen_is_brought_back(
    new_shell: Callable[[], OverlayShell], ui_state_file: Path
) -> None:
    UiState(ui_state_file)
    state = UiState(ui_state_file)
    state.panel = PanelPlace(9000, -400, "gone")
    state.save()
    shell = new_shell()
    shell.show_bar()
    assert SCREEN.contains(shell.bar.geometry())


def test_the_panel_stays_on_screen_when_the_answer_makes_it_taller(shell: OverlayShell) -> None:
    shell.show_bar()
    drag(shell.bar, QPoint(200, 8), QPoint(300, 640))  # low on the screen
    shell.bar.set_answer("\n\n".join(f"line {i} of a long answer" for i in range(40)))
    QApplication.processEvents()
    assert SCREEN.contains(shell.bar.geometry())
    assert (
        shell.bar.answer.height() <= command_bar.ANSWER_MAX_HEIGHT + 6
    )  # it scrolls, it does not grow without end


def test_dragging_the_orb_makes_the_panel_open_next_to_the_new_place(shell: OverlayShell) -> None:
    shell.show_bar()
    drag(shell.bar, QPoint(200, 8), QPoint(300, 380))
    shell.bar.minimize.click()
    drag(shell.orb.disc, centre_of_disc(shell), QPoint(8, 100))  # left edge
    shell.show_bar()
    assert shell.bar.geometry().left() > disc_rect(shell).right() - 4  # to the right of the orb now
    assert shell.ui_state.panel is None


def test_the_panel_follows_a_move_between_two_monitors(shell: OverlayShell, monitors: list[Area]) -> None:
    monitors[:] = [Area("A", QRect(0, 0, 1000, 700)), Area("B", QRect(1000, 0, 1000, 700))]
    shell.show_bar()
    drag(shell.bar, QPoint(200, 8), QPoint(1500, 300))
    assert monitors[1].rect.contains(shell.bar.geometry())
    saved = shell.ui_state.panel
    assert saved is not None and saved.screen == "B"


# ---- Esc and the orb's look ------------------------------------------------------------------------------


def test_esc_in_the_idle_panel_collapses_it_and_keeps_the_draft(shell: OverlayShell) -> None:
    from PySide6.QtTest import QTest

    shell.show_bar()
    shell.bar.input.setText("half a thought")
    QTest.keyClick(shell.bar.input, Qt.Key.Key_Escape)
    assert not shell.bar.isVisible() and shell.orb.isVisible()
    assert shell.bar.input.text() == "half a thought"


def test_esc_does_not_fold_the_panel_away_while_it_is_busy(shell: OverlayShell) -> None:
    from PySide6.QtTest import QTest

    shell.show_bar()
    shell.start_session()
    QTest.keyClick(shell.bar.input, Qt.Key.Key_Escape)
    assert shell.bar.isVisible()


def test_the_orb_shows_what_the_agent_is_doing(shell: OverlayShell) -> None:
    shell.show_bar()
    shell.start_session()
    assert shell.orb.state is BarState.ACTING
    shell.pause()
    assert shell.orb.state is BarState.PAUSED
    shell.end_session()
    assert shell.orb.state is BarState.IDLE
