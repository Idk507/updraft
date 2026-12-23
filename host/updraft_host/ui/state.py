"""Where the orb and the panel were left, so they come back to the same place after a restart.

A small JSON file: ``$UPDRAFT_UI_STATE`` if that is set (tests always set it), else ``~/.updraft/ui.json``.
Positions are a convenience, never a safety fact: a missing, damaged or hostile file only means "use the
defaults", and every position read from it is clamped onto a real screen before a window is moved there.
Nothing in this file is a secret and nothing here ever holds text the user or the agent typed.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

STATE_ENV = "UPDRAFT_UI_STATE"
EDGES = ("left", "right", "top", "bottom")
_LIMIT = 1_000_000  # no real screen coordinate is anywhere near this


def default_path() -> Path:
    override = os.environ.get(STATE_ENV, "").strip()
    return Path(override) if override else Path.home() / ".updraft" / "ui.json"


@dataclass(frozen=True)
class OrbPlace:
    """The orb sits on one edge of one screen, ``along`` (0..1) of the way down or across it."""

    edge: str = "right"
    along: float = 0.62
    screen: str = ""


@dataclass(frozen=True)
class PanelPlace:
    """Where the user dragged the panel to (top-left corner, logical px) and on which screen."""

    x: int
    y: int
    screen: str = ""


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if abs(float(value)) < _LIMIT else None
    except OverflowError:  # a 400-digit integer
        return None


def _name(value: object) -> str:
    return value[:200] if isinstance(value, str) else ""


class UiState:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self.orb: OrbPlace | None = None
        self.panel: PanelPlace | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> UiState:
        state = cls(path)
        try:
            if state.path.stat().st_size > 65_536:
                return state  # not something Updraft wrote
            raw = json.loads(state.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, OverflowError, RecursionError):
            return state
        if not isinstance(raw, dict):
            return state
        orb = raw.get("orb")
        if isinstance(orb, dict):
            along = _number(orb.get("along"))
            edge = orb.get("edge")
            if edge in EDGES and along is not None:
                state.orb = OrbPlace(str(edge), min(1.0, max(0.0, along)), _name(orb.get("screen")))
        panel = raw.get("panel")
        if isinstance(panel, dict):
            x, y = _number(panel.get("x")), _number(panel.get("y"))
            if x is not None and y is not None:
                state.panel = PanelPlace(round(x), round(y), _name(panel.get("screen")))
        return state

    def save(self) -> bool:
        """Best effort and atomic. A read-only home folder must never stop the app, so failure is a False."""
        data: dict[str, object] = {}
        if self.orb is not None:
            data["orb"] = {
                "edge": self.orb.edge,
                "along": round(self.orb.along, 4),
                "screen": self.orb.screen,
            }
        if self.panel is not None:
            data["panel"] = {"x": self.panel.x, "y": self.panel.y, "screen": self.panel.screen}
        temp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            with contextlib.suppress(OSError):
                temp.unlink()
            return False
        return True
