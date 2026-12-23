"""The orb widget, the position file and the placement rules, with no shell and no real windows."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication
from updraft_host.ui import placement, theme
from updraft_host.ui.command_bar import BarState, CommandBar
from updraft_host.ui.orb import SIZE, Orb
from updraft_host.ui.qa.checks import Finding
from updraft_host.ui.qa.matrix import ensure_fonts, make_palette, run_matrix
from updraft_host.ui.state import STATE_ENV, OrbPlace, PanelPlace, UiState


@pytest.fixture(autouse=True)
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[QApplication]:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    ensure_fonts()
    monkeypatch.setattr(theme, "system_high_contrast", lambda: False)
    palette, direction = instance.palette(), instance.layoutDirection()
    instance.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    instance.setPalette(make_palette("light"))
    yield instance
    instance.setPalette(palette)
    instance.setLayoutDirection(direction)


def _mouse(kind: QEvent.Type, where: QPoint, local: QPoint | None = None) -> QMouseEvent:
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    return QMouseEvent(
        kind,
        QPointF(where if local is None else local),
        QPointF(where),
        button,
        held,
        Qt.KeyboardModifier.NoModifier,
    )


def _send(orb: Orb, kind: QEvent.Type, where: QPoint) -> None:
    QApplication.sendEvent(orb.disc, _mouse(kind, where))


# ---- the orb --------------------------------------------------------------------------------------------


def test_the_orb_is_a_small_round_window() -> None:
    orb = Orb()
    orb.show()
    assert 56 <= orb.width() <= 64 and orb.height() == orb.width()  # the disc alone: no Stop yet
    assert orb.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_a_click_is_a_click_and_a_drag_is_not() -> None:
    orb = Orb()
    orb.show()
    clicks = QSignalSpy(orb.clicked)
    dropped = QSignalSpy(orb.drag_finished)
    centre = QPoint(SIZE // 2, SIZE // 2)
    _send(orb, QEvent.Type.MouseButtonPress, centre)
    _send(orb, QEvent.Type.MouseButtonRelease, centre)
    assert clicks.count() == 1 and dropped.count() == 0
    start = orb.pos()
    _send(orb, QEvent.Type.MouseButtonPress, centre)
    _send(orb, QEvent.Type.MouseMove, centre + QPoint(0, 0))
    far = orb.mapToGlobal(centre) + QPoint(40, 25)
    QApplication.sendEvent(orb.disc, _mouse(QEvent.Type.MouseMove, far))
    QApplication.sendEvent(orb.disc, _mouse(QEvent.Type.MouseButtonRelease, far))
    assert clicks.count() == 1 and dropped.count() == 1  # no second click
    assert orb.pos() != start


def test_a_tiny_wobble_while_clicking_is_still_a_click() -> None:
    orb = Orb()
    orb.show()
    clicks = QSignalSpy(orb.clicked)
    centre = QPoint(SIZE // 2, SIZE // 2)
    _send(orb, QEvent.Type.MouseButtonPress, centre)
    _send(orb, QEvent.Type.MouseMove, centre + QPoint(1, 1))
    _send(orb, QEvent.Type.MouseButtonRelease, centre + QPoint(1, 1))
    assert clicks.count() == 1


def test_the_orb_can_be_opened_from_the_keyboard() -> None:
    orb = Orb()
    orb.show()
    clicks = QSignalSpy(orb.clicked)
    QTest.keyClick(orb.disc, Qt.Key.Key_Space)
    QTest.keyClick(orb.disc, Qt.Key.Key_Return)
    assert clicks.count() == 2
    assert orb.disc.accessibleName().startswith("Updraft")


def test_stop_on_the_orb_emits_stop_and_each_state_has_its_own_look() -> None:
    orb = Orb()
    orb.show()
    orb.set_can_act(True)
    stops = QSignalSpy(orb.stop_requested)
    orb.stop.click()
    assert stops.count() == 1
    looks = set()
    for state in BarState:
        orb.set_state(state)
        looks.add(orb.disc.grab().toImage().constBits().tobytes())
    assert len(looks) == len(BarState)  # no two states look the same: colour is never the only signal


def test_the_stop_pill_goes_on_the_requested_side_and_the_disc_does_not_move() -> None:
    orb = Orb()
    orb.move(300, 200)
    orb.show()
    where = orb.disc.mapToGlobal(QPoint(0, 0))
    orb.set_can_act(True)
    assert orb.disc.mapToGlobal(QPoint(0, 0)) == where
    orb.set_stop_side("left")
    assert orb.disc.mapToGlobal(QPoint(0, 0)) == where
    assert orb.stop.geometry().right() < orb.disc.geometry().left()
    orb.set_stop_side("right")
    assert orb.stop.geometry().left() > orb.disc.geometry().right()


@pytest.mark.parametrize("factory", ["build", "build_working", "build_needs_you"])
def test_orb_passes_the_gui_quality_matrix(factory: str) -> None:
    from updraft_host.ui import orb

    findings: list[Finding] = [f for f in run_matrix(getattr(orb, factory)) if f.severity == "error"]
    assert findings == []


@pytest.mark.parametrize("factory", ["build", "build_error", "build_answer"])
def test_the_panel_still_passes_the_gui_quality_matrix(factory: str) -> None:
    from updraft_host.ui import command_bar

    findings = [f for f in run_matrix(getattr(command_bar, factory)) if f.severity == "error"]
    assert findings == []


# ---- the panel ------------------------------------------------------------------------------------------


def test_the_panel_is_compact_and_moves_when_its_grip_is_dragged() -> None:
    bar = CommandBar()
    bar.move(200, 200)
    bar.show()
    assert bar.width() <= 480
    moves = QSignalSpy(bar.moved)
    dropped = QSignalSpy(bar.drag_finished)
    here = bar.mapToGlobal(QPoint(200, 6))
    for kind, where in (
        (QEvent.Type.MouseButtonPress, here),
        (QEvent.Type.MouseMove, here + QPoint(50, 30)),
        (QEvent.Type.MouseButtonRelease, here + QPoint(50, 30)),
    ):
        QApplication.sendEvent(bar, _mouse(kind, where, bar.mapFromGlobal(where)))
    assert bar.pos() == QPoint(250, 230)
    assert moves.count() >= 1 and dropped.count() == 1


def test_esc_collapses_an_idle_panel_but_not_a_busy_one() -> None:
    bar = CommandBar()
    bar.show()
    spy = QSignalSpy(bar.minimize_requested)
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    assert spy.count() == 1
    bar.set_state(BarState.ACTING)
    QTest.keyClick(bar.input, Qt.Key.Key_Escape)
    assert spy.count() == 1


def test_the_panel_announces_its_state_for_the_orb() -> None:
    bar = CommandBar()
    seen: list[object] = []
    bar.state_changed.connect(seen.append)
    bar.set_state(BarState.THINKING)
    assert seen[-1] is BarState.THINKING


# ---- the position file ---------------------------------------------------------------------------------


def test_the_state_file_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "a" / "ui.json"
    state = UiState(path)
    state.orb = OrbPlace("left", 0.25, "DISPLAY1")
    state.panel = PanelPlace(10, 20, "DISPLAY1")
    assert state.save()
    again = UiState.load(path)
    assert again.orb == state.orb and again.panel == state.panel


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "null",
        '{"orb": 5}',
        '{"orb": {"edge": "up", "along": 1}}',
        '{"orb": {"edge": "left", "along": "x"}}',
        '{"panel": {"x": 1e99, "y": 2}}',
        '{"panel": {"x": true, "y": 2}}',
        '{"panel": {"x": "1", "y": 2}}',
    ],
)
def test_a_damaged_or_hostile_state_file_means_defaults(tmp_path: Path, text: str) -> None:
    path = tmp_path / "ui.json"
    path.write_text(text, encoding="utf-8")
    state = UiState.load(path)
    assert state.orb is None and state.panel is None


def test_an_out_of_range_orb_fraction_is_clamped(tmp_path: Path) -> None:
    path = tmp_path / "ui.json"
    path.write_text(json.dumps({"orb": {"edge": "top", "along": 7}}), encoding="utf-8")
    state = UiState.load(path)
    assert state.orb is not None and state.orb.along == 1.0


def test_an_unwritable_state_file_never_raises(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert UiState(blocker / "ui.json").save() is False


def test_the_state_file_location_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "mine.json"))
    assert UiState().path == tmp_path / "mine.json"


# ---- placement -----------------------------------------------------------------------------------------

AREA = QRect(0, 0, 1000, 600)
SIZE_ORB = QSize(64, 64)


def test_clamp_keeps_a_rectangle_inside_the_area() -> None:
    assert placement.clamp(QRect(-50, -50, 100, 100), AREA) == QRect(0, 0, 100, 100)
    assert placement.clamp(QRect(990, 590, 100, 100), AREA) == QRect(900, 500, 100, 100)
    assert placement.clamp(QRect(0, 0, 2000, 900), AREA).topLeft() == QPoint(0, 0)  # bigger: corner on screen


@pytest.mark.parametrize(
    ("point", "edge"),
    [
        (QPoint(50, 300), "left"),
        (QPoint(950, 300), "right"),
        (QPoint(500, 40), "top"),
        (QPoint(500, 560), "bottom"),
    ],
)
def test_snap_goes_to_the_nearest_edge(point: QPoint, edge: str) -> None:
    rect = QRect(point - QPoint(32, 32), SIZE_ORB)
    got, _fraction, snapped = placement.snap(rect, AREA, 4)
    assert got == edge and AREA.contains(snapped)


def test_edge_rect_inverts_along() -> None:
    rect = placement.edge_rect("right", 0.5, SIZE_ORB, AREA, 4)
    assert placement.along(rect, "right", AREA, 4) == pytest.approx(0.5, abs=0.01)


def test_pick_area_prefers_the_named_screen_then_the_one_under_the_point() -> None:
    a, b = placement.Area("A", QRect(0, 0, 100, 100)), placement.Area("B", QRect(100, 0, 100, 100))
    assert placement.pick_area([a, b], name="B") is b
    assert placement.pick_area([a, b], name="gone", point=QPoint(150, 5)) is b
    assert placement.pick_area([a, b], point=QPoint(900, 900)) is b  # nearest
    assert placement.pick_area([a, b]) is a


def test_a_card_never_lands_on_what_it_belongs_to() -> None:
    for anchor in (
        QRect(930, 300, 64, 64),
        QRect(6, 6, 64, 64),
        QRect(480, 530, 64, 64),
        QRect(300, 100, 440, 130),
    ):
        card = placement.next_to(anchor, QSize(520, 230), AREA, 8)
        assert AREA.contains(card) and not card.intersects(anchor)
