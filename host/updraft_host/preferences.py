"""What the user chose in Settings, apart from the API key: one small JSON file in ~/.updraft."""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

PATH_ENV = "UPDRAFT_SETTINGS"  # tests point this at a throwaway file

Mode = Literal["watch", "drive"]


@dataclass(frozen=True)
class Preferences:
    mode: Mode = "watch"  # anything unknown or unreadable falls back to Watch-only


def path() -> Path:
    override = os.environ.get(PATH_ENV)
    return Path(override) if override else Path.home() / ".updraft" / "settings.json"


def load() -> Preferences:
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("mode") == "drive":
            return Preferences(mode="drive")
    return Preferences()


def save(preferences: Preferences) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = target.with_name(target.name + ".new")
    fresh.write_text(json.dumps(asdict(preferences), indent=2) + "\n", encoding="utf-8")
    fresh.replace(target)  # atomic: a crash leaves the old file or the new one, never half of one
