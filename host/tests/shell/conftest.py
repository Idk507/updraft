"""Fixtures for the shell tests: a fake Win32 window world with one style word and one capture affinity PER
window handle (the overlay tests use one shared handle; the shell has two windows, the bar and the pill)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget
from updraft_host.overlay import winapi
from updraft_host.overlay import window as win


class World:
    def __init__(self) -> None:
        self.exclude_fails = False
        self._handles: dict[int, int] = {}  # id(widget) -> fake hwnd
        self._widgets: dict[int, QWidget] = {}  # fake hwnd -> widget
        self.style: dict[int, int] = {}
        self.affinity: dict[int, int] = {}

    def handle(self, widget: QWidget) -> int:
        key = id(widget)
        if key not in self._handles:
            hwnd = 1000 + len(self._handles)
            self._handles[key] = hwnd
            self._widgets[hwnd] = widget
        return self._handles[key]

    def style_of(self, widget: QWidget) -> int:
        return self.style.get(self.handle(widget), 0)

    def break_exclusion(self, widget: QWidget) -> None:
        """Lose the exclusion AND make repair impossible."""
        self.affinity[self.handle(widget)] = winapi.WDA_NONE
        self.exclude_fails = True

    def install(self, mp: pytest.MonkeyPatch) -> None:
        mp.setattr(win, "hwnd_of", self.handle)
        mp.setattr(winapi, "get_ex_style", lambda h: self.style.get(h, 0))
        mp.setattr(winapi, "get_display_affinity", lambda h: self.affinity.get(h, winapi.WDA_NONE))

        def set_bits(h: int, *, add: int = 0, remove: int = 0) -> int:
            self.style[h] = (self.style.get(h, 0) | add) & ~remove
            return self.style[h]

        def exclude(h: int) -> None:
            if self.exclude_fails:
                raise winapi.OverlayError("simulated: exclusion unavailable")
            self.affinity[h] = winapi.WDA_EXCLUDEFROMCAPTURE

        def topmost(h: int) -> None:
            self.style[h] = self.style.get(h, 0) | winapi.WS_EX_TOPMOST

        def visible(h: int) -> bool:
            widget = self._widgets.get(h)
            try:
                return widget is not None and widget.isVisible()
            except RuntimeError:
                return False  # the widget was deleted

        def reachable(h: int, stop_rect: tuple[int, int, int, int]) -> list[str]:
            return [] if visible(h) else ["not visible"]

        mp.setattr(winapi, "window_rect", lambda h: (0, 0, 400, 60))
        mp.setattr(winapi, "window_reachable", reachable)
        mp.setattr(winapi, "set_ex_style_bits", set_bits)
        mp.setattr(winapi, "exclude_from_capture", exclude)
        mp.setattr(winapi, "set_topmost", topmost)
        mp.setattr(winapi, "is_window_visible", visible)
        mp.setattr(winapi, "hide_window", lambda h: None)
        mp.setattr(winapi, "require_capture_exclusion_support", lambda: None)
        mp.setattr(win, "find_unexcluded_windows", lambda: [])


@pytest.fixture(autouse=True)
def ui_state_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Where the orb and the panel remember their place: a throwaway file, never the real home folder."""
    path = tmp_path / "ui-state" / "ui.json"
    monkeypatch.setenv("UPDRAFT_UI_STATE", str(path))
    return path


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    fake = World()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def pump(app: QApplication) -> Iterator[None]:
    yield
    app.processEvents()
