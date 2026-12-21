"""The companion cursor widget (ADR 0012, stage R4), with no shell and no real windows: the path it flies, its
state machine, reduced motion, the hide timer and its look. The window rules (attach, click-through, capture
exclusion, re-verification) are in tests/shell/test_cursor_in_shell.py."""

from __future__ import annotations

import itertools
import os
import threading
from collections.abc import Callable, Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QWidget
from updraft_host.ui import cursor as cursor_module
from updraft_host.ui import theme
from updraft_host.ui.cursor import (
    FRAME_MS,
    HIDE_AFTER_MS,
    HOTSPOT,
    CompanionCursor,
    CursorState,
    ScreenGeometry,
    ease_out_cubic,
    path_points,
    steps_for,
    to_logical,
)
from updraft_host.ui.qa.matrix import make_palette, run_matrix


@pytest.fixture(autouse=True)
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[QApplication]:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    monkeypatch.setattr(theme, "system_high_contrast", lambda: False)
    palette = instance.palette()
    instance.setPalette(make_palette("light"))
    yield instance
    instance.setPalette(palette)


class StubGuard:
    """What ``win.attach`` returns, as far as the cursor cares: the only way it may be shown."""

    def __init__(self, widget: QWidget) -> None:
        self.widget = widget
        self.shows = 0

    def show(self) -> None:
        self.shows += 1
        self.widget.show()


def make(*, animate: bool = True, guarded: bool = True) -> CompanionCursor:
    cursor = CompanionCursor(screens=lambda: [], animations=lambda: animate)
    if guarded:
        cursor.bind(StubGuard(cursor))  # type: ignore[arg-type]
    return cursor


def run_glide(cursor: CompanionCursor) -> list[tuple[int, int]]:
    """Step a glide frame by frame (what the frame timer does) and return where the cursor was each frame."""
    seen: list[tuple[int, int]] = []
    for _ in range(1000):
        if not cursor.is_gliding:
            break
        cursor.advance()
        assert cursor.position is not None
        seen.append(cursor.position)
    return seen


# ---- the path, pure ------------------------------------------------------------------------------------


def test_ease_out_cubic_runs_from_zero_to_one_and_never_goes_back() -> None:
    values = [ease_out_cubic(i / 100) for i in range(101)]
    assert values[0] == 0.0 and values[-1] == 1.0
    assert all(b >= a for a, b in itertools.pairwise(values))
    assert ease_out_cubic(-3) == 0.0 and ease_out_cubic(9) == 1.0  # outside the range is clamped


def test_ease_out_is_fast_first_and_slow_last() -> None:
    assert ease_out_cubic(0.5) > 0.85  # most of the way in half the time
    steps = [ease_out_cubic((i + 1) / 20) - ease_out_cubic(i / 20) for i in range(20)]
    assert all(b <= a + 1e-12 for a, b in itertools.pairwise(steps))  # every step smaller than the last


@pytest.mark.parametrize("steps", [1, 2, 15, 16, 60])
@pytest.mark.parametrize(
    ("start", "end"),
    [
        ((0, 0), (800, 450)),
        ((800, 450), (0, 0)),
        ((100, 700), (900, 20)),
        ((5, 5), (5, 400)),
        ((-300, 50), (1900, 50)),
    ],
)
def test_path_points_has_n_points_ends_on_the_target_and_is_monotone(
    start: tuple[int, int], end: tuple[int, int], steps: int
) -> None:
    points = path_points(start, end, steps)
    assert len(points) == steps
    assert points[-1] == end  # exactly, not "close"
    for axis in (0, 1):
        sign = 1 if end[axis] >= start[axis] else -1
        along = [start[axis], *(p[axis] for p in points)]
        assert all(sign * (b - a) >= 0 for a, b in itertools.pairwise(along))
        assert all(
            min(start[axis], end[axis]) <= v <= max(start[axis], end[axis]) for v in along
        )  # no overshoot


def test_path_points_slow_down_towards_the_target() -> None:
    points = path_points((0, 0), (1000, 0), 20)
    xs = [0, *(p[0] for p in points)]
    steps = [b - a for a, b in itertools.pairwise(xs)]
    assert steps[0] > 100 > steps[-1] and all(b <= a + 1 for a, b in itertools.pairwise(steps))


def test_path_points_for_nothing_to_walk_is_just_the_target() -> None:
    assert path_points((3, 4), (30, 40), 0) == [(30, 40)]
    assert path_points((7, 7), (7, 7), 5) == [(7, 7)] * 5


def test_a_glide_of_250_ms_is_about_sixteen_frames() -> None:
    assert steps_for(250) == round(250 / FRAME_MS) == 16
    assert steps_for(1) == 2  # never a single frame: it must still look like a glide


# ---- physical pixels -> Qt's logical pixels ------------------------------------------------------------


def test_physical_pixels_become_logical_with_the_screen_they_are_on() -> None:
    primary = ScreenGeometry(QRect(0, 0, 1536, 864), 1.25)  # a 1920 x 1080 panel at 125 percent
    second = ScreenGeometry(QRect(1920, 0, 1920, 1080), 1.0)
    screens = [primary, second]
    assert to_logical((1000, 500), screens).x() == pytest.approx(800.0)
    assert to_logical((1000, 500), screens).y() == pytest.approx(400.0)
    assert to_logical((2000, 100), screens).toPoint().x() == 2000  # the 100 percent screen is unchanged
    assert to_logical((9999, 9999), screens).x() == pytest.approx(
        9999.0
    )  # off every screen: nearest, still sane
    assert to_logical((5, 6), []).toPoint().x() == 5  # no screens known: as given


def test_the_window_puts_the_arrow_tip_on_the_target_pixel() -> None:
    cursor = make()
    cursor.glide_to(500, 300, 0)
    assert cursor.pos().x() + round(HOTSPOT.x()) == 500 and cursor.pos().y() + round(HOTSPOT.y()) == 300


def test_the_window_follows_a_scaled_screen() -> None:
    cursor = CompanionCursor(
        screens=lambda: [ScreenGeometry(QRect(0, 0, 1536, 864), 1.25)], animations=lambda: False
    )
    cursor.bind(StubGuard(cursor))  # type: ignore[arg-type]
    cursor.glide_to(1000, 500, 0)
    assert cursor.pos().x() + round(HOTSPOT.x()) == 800 and cursor.pos().y() + round(HOTSPOT.y()) == 400


# ---- INV-11: it never shows itself without a guard -----------------------------------------------------


def test_inv11_without_a_guard_the_cursor_is_never_shown() -> None:
    cursor = make(guarded=False)
    cursor.glide_to(100, 100, 0)
    cursor.point_at(120, 120, 0)
    cursor.set_state(CursorState.PAUSED)
    assert not cursor.isVisible()
    assert cursor.position == (120, 120)  # it still knows where the agent is


def test_inv11_it_is_shown_through_the_guard_and_not_when_the_guard_refuses() -> None:
    cursor = make()
    guard = cursor._guard
    assert isinstance(guard, StubGuard)
    cursor.glide_to(100, 100, 0)
    assert guard.shows == 1 and cursor.isVisible()
    cursor.hide_now()
    guard.show = lambda: None  # type: ignore[method-assign]  # a guard that found the window unsafe shows nothing
    cursor.glide_to(110, 110, 0)
    assert not cursor.isVisible()


def test_inv7_the_widget_takes_no_mouse_and_no_focus() -> None:
    cursor = make()
    cursor.glide_to(100, 100, 0)
    assert cursor.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert cursor.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert cursor.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    cursor.setFocus()
    cursor.activateWindow()
    assert not cursor.hasFocus() and QApplication.focusWidget() is not cursor
    assert cursor.width() <= 36 and cursor.height() <= 36  # small


# ---- the glide state machine ---------------------------------------------------------------------------


def test_a_glide_flies_frame_by_frame_and_lands_exactly_once() -> None:
    cursor = make()
    cursor.glide_to(100, 100, 0)  # it is somewhere
    cursor.set_state(CursorState.WORKING)
    done = QSignalSpy(cursor.glide_finished)
    cursor.glide_to(700, 400, 250)
    assert cursor.state is CursorState.FLYING and cursor.is_gliding and cursor.position == (100, 100)
    frames = run_glide(cursor)
    assert len(frames) == steps_for(250)
    assert frames == path_points((100, 100), (700, 400), steps_for(250))  # the test sees what was drawn
    assert cursor.visible_path == tuple(frames)
    assert cursor.position == (700, 400) and not cursor.is_gliding
    assert cursor.state is CursorState.WORKING  # back to what the agent is doing
    assert done.count() == 1
    cursor.advance()  # a stray frame after landing changes nothing
    assert cursor.position == (700, 400) and done.count() == 1


def test_the_first_glide_appears_at_the_target_the_next_starts_where_it_was() -> None:
    cursor = make()
    cursor.glide_to(400, 300, 250)
    assert not cursor.is_gliding and cursor.position == (400, 300) and cursor.isVisible()
    cursor.glide_to(500, 300, 250)
    assert cursor.is_gliding and cursor.position == (400, 300)


def test_a_new_glide_takes_over_from_where_the_last_one_was() -> None:
    cursor = make()
    cursor.glide_to(0, 0, 0)
    cursor.glide_to(1000, 0, 250)
    for _ in range(4):
        cursor.advance()
    halfway = cursor.position
    assert halfway is not None and 0 < halfway[0] < 1000
    cursor.glide_to(0, 500, 250)
    assert cursor.position == halfway and cursor.is_gliding
    run_glide(cursor)
    assert cursor.position == (0, 500)


def test_an_explicit_start_is_where_the_glide_begins() -> None:
    cursor = make()
    cursor.glide_to(900, 900, 0)
    cursor.glide_to(300, 300, 250, start=(100, 100))
    assert cursor.position == (100, 100)
    assert run_glide(cursor) == path_points((100, 100), (300, 300), steps_for(250))


def test_the_executors_callback_works_from_another_thread(app: QApplication) -> None:
    cursor = make()
    cursor.set_state(CursorState.WORKING)  # a stopped or finished agent shows nothing (R4 review)
    worker = threading.Thread(target=cursor.follow, args=((50, 60), (400, 200), 0))
    worker.start()
    worker.join()
    assert cursor.position is None  # nothing moved on the executor's thread
    QTest.qWait(50)  # the Qt thread picks it up
    assert cursor.position == (400, 200) and cursor.isVisible()


def test_set_state_idle_forgets_the_place_and_hides() -> None:
    cursor = make(animate=False)
    cursor.glide_to(100, 100, 0)
    cursor.set_state(CursorState.IDLE)
    QTest.qWait(150)
    assert cursor.position is None and not cursor.isVisible()
    cursor.set_state(CursorState.WORKING)
    assert not cursor.isVisible()  # nowhere to point yet


def test_flying_is_derived_not_chosen() -> None:
    cursor = make()
    cursor.set_state(CursorState.FLYING)
    assert cursor.state is CursorState.WORKING
    cursor.glide_to(10, 10, 0)
    cursor.glide_to(500, 10, 250)
    assert cursor.state is CursorState.FLYING
    cursor.set_state(CursorState.PAUSED)  # paused in mid-air: the glide ends where it is, state follows
    assert cursor.state is CursorState.FLYING  # still gliding until it lands
    run_glide(cursor)
    assert cursor.state is CursorState.PAUSED


def test_hide_now_stops_a_glide_and_hides_at_once() -> None:
    cursor = make()
    cursor.glide_to(0, 0, 0)
    cursor.glide_to(900, 900, 250)
    cursor.advance()
    cursor.hide_now()
    assert not cursor.isVisible() and not cursor.is_gliding
    stopped = cursor.position
    cursor.advance()
    assert cursor.position == stopped  # nothing moves any more
    assert not cursor._frame.isActive() and not cursor._hide_timer.isActive()


def test_state_changes_are_announced_once() -> None:
    cursor = make()
    changes = QSignalSpy(cursor.state_changed)
    cursor.set_state(CursorState.WORKING)
    cursor.set_state(CursorState.WORKING)
    cursor.set_state(CursorState.DONE)
    assert changes.count() == 2


def test_point_at_pulses_a_ring_when_it_lands() -> None:
    cursor = make()
    cursor.glide_to(0, 0, 0)
    cursor.point_at(300, 300, 250)
    assert cursor._pulse is None  # not yet: it is still flying
    run_glide(cursor)
    assert cursor._pulse_anim.state() == cursor._pulse_anim.State.Running
    faded = QSignalSpy(cursor._pulse_anim.finished)  # stop() does not emit it: it ran out
    cursor._hide_timer.stop()  # a long stall must not let the hide cut the ring short
    assert cursor._pulse_anim.duration() == cursor_module.PULSE_MS
    assert faded.wait(5000)
    assert cursor._pulse is None  # the ring has faded away
    cursor.glide_to(310, 310, 0)
    assert cursor._pulse_anim.state() != cursor._pulse_anim.State.Running  # a plain glide has no ring


# ---- reduced motion ------------------------------------------------------------------------------------


def test_with_animations_off_the_cursor_jumps_instead_of_gliding() -> None:
    cursor = make(animate=False)
    cursor.glide_to(100, 100, 0)
    landed = QSignalSpy(cursor.glide_finished)
    cursor.glide_to(900, 500, 250)
    assert not cursor.is_gliding and not cursor._frame.isActive()
    assert cursor.position == (900, 500) and cursor.visible_path == ((900, 500),)
    assert cursor.state is not CursorState.FLYING
    assert landed.count() == 1


def test_with_animations_off_nothing_spins_and_there_is_no_pulse() -> None:
    cursor = make(animate=False)
    cursor.glide_to(100, 100, 0)
    cursor.set_state(CursorState.WORKING)
    cursor.point_at(200, 200, 250)
    assert not cursor._spin.isActive()
    assert cursor._pulse_anim.state() != cursor._pulse_anim.State.Running


def test_with_animations_off_it_only_fades() -> None:
    cursor = make(animate=False)
    cursor.glide_to(100, 100, 0)
    assert cursor.isVisible()
    cursor.hide_now()
    cursor.glide_to(300, 300, 0)
    assert cursor._fade.duration() <= cursor_module.REDUCED_FADE_MS  # a short fade, no movement


def test_with_animations_on_working_spins_and_the_spinner_stops_when_it_hides() -> None:
    cursor = make(animate=True)
    cursor.glide_to(100, 100, 0)
    cursor.set_state(CursorState.WORKING)
    assert cursor._spin.isActive()
    cursor.hide_now()
    assert not cursor._spin.isActive()


# ---- the hide timer ------------------------------------------------------------------------------------


def test_it_hides_about_one_second_after_the_last_glide() -> None:
    assert 1000 <= HIDE_AFTER_MS <= 1500
    cursor = make(animate=False)
    cursor.glide_to(100, 100, 0)
    assert cursor._hide_timer.isActive() and cursor._hide_timer.interval() == HIDE_AFTER_MS
    cursor._hide_timer.stop()
    cursor._on_hide_timeout()  # the timer firing
    QTest.qWait(cursor_module.REDUCED_FADE_MS + 100)
    assert not cursor.isVisible()


def test_every_glide_restarts_the_hide_timer_and_a_glide_in_flight_holds_it() -> None:
    cursor = make()
    cursor.glide_to(0, 0, 0)
    cursor.glide_to(500, 0, 250)
    assert not cursor._hide_timer.isActive()  # still flying: not the moment to hide
    cursor._on_hide_timeout()
    assert cursor.isVisible() and cursor.is_gliding
    run_glide(cursor)
    assert cursor._hide_timer.isActive()


def test_while_the_agent_is_working_the_cursor_stays_up() -> None:
    cursor = make()
    cursor.glide_to(100, 100, 0)
    cursor.set_state(CursorState.WORKING)
    assert not cursor._hide_timer.isActive()
    cursor._on_hide_timeout()
    QTest.qWait(250)
    assert cursor.isVisible()
    cursor.set_state(CursorState.DONE)
    assert cursor._hide_timer.isActive()  # done: a moment, then it goes


@pytest.mark.parametrize("state", [CursorState.PAUSED, CursorState.DONE, CursorState.ERROR])
def test_paused_done_and_error_show_where_it_was_then_go(state: CursorState) -> None:
    cursor = make()
    cursor.glide_to(100, 100, 0)
    cursor.hide_now()
    cursor.set_state(state)
    assert cursor.isVisible() and cursor.position == (100, 100)
    assert cursor._hide_timer.isActive()


# ---- how it looks --------------------------------------------------------------------------------------


def _look(cursor: CompanionCursor) -> bytes:
    return bytes(cursor.grab().toImage().constBits())


def test_each_state_has_its_own_look_so_colour_is_never_the_only_signal() -> None:
    looks: dict[str, bytes] = {}
    cursor = make(animate=False)
    cursor.glide_to(0, 0, 0)
    for state in (
        CursorState.IDLE,
        CursorState.WORKING,
        CursorState.PAUSED,
        CursorState.DONE,
        CursorState.ERROR,
    ):
        cursor._base = state
        looks[state.value] = _look(cursor)
    cursor._base = CursorState.WORKING
    cursor._gliding = True
    looks["flying"] = _look(cursor)
    assert len(set(looks.values())) == len(looks)


def test_the_ring_swells_when_pointing() -> None:
    cursor = make(animate=False)
    cursor.glide_to(0, 0, 0)
    cursor._base = CursorState.WORKING
    rest = _look(cursor)
    cursor._pulse = 0.5
    assert _look(cursor) != rest


@pytest.mark.parametrize("theme_name", ["light", "dark", "high_contrast"])
def test_it_draws_something_on_a_clear_background_in_every_theme(theme_name: str, app: QApplication) -> None:
    app.setPalette(make_palette(theme_name))
    cursor = make(animate=False)
    cursor.glide_to(0, 0, 0)
    cursor._base = CursorState.DONE
    image = cursor.grab().toImage()
    opaque = sum(
        1 for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 0
    )
    assert opaque > 150
    assert (
        image.pixelColor(image.width() - 1, 0).alpha() == 0
    )  # the window is transparent where nothing is drawn


@pytest.mark.parametrize("factory", ["build", "build_working", "build_paused", "build_done", "build_error"])
def test_the_cursor_passes_the_gui_quality_matrix(factory: str) -> None:
    findings = [f for f in run_matrix(getattr(cursor_module, factory)) if f.severity == "error"]
    assert findings == []


def test_the_factories_return_widgets(app: QApplication) -> None:
    builders: list[Callable[[object], QWidget]] = [
        cursor_module.build,
        cursor_module.build_working,
        cursor_module.build_paused,
        cursor_module.build_done,
        cursor_module.build_error,
    ]
    assert all(isinstance(b(None), CompanionCursor) for b in builders)


def test_inv11_a_follow_is_dropped_when_the_agent_is_paused_or_idle(app: QApplication) -> None:
    for state in (CursorState.IDLE, CursorState.PAUSED, CursorState.DONE):
        cursor = make()
        cursor.set_state(state)
        cursor._on_follow((10, 10), (300, 300), 0)
        assert cursor.position is None, state
