"""What the user chose in Settings, apart from the API key: one small JSON file in ~/.updraft."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

PATH_ENV = "UPDRAFT_SETTINGS"  # tests point this at a throwaway file

Mode = Literal["watch", "drive"]


VERSION = 2  # 1 was written while Watch-only was the default; a saved "watch" then was not a choice


@dataclass(frozen=True)
class Preferences:
    mode: Mode = "drive"  # ADR 0012: Updraft acts by default; Watch-only is one click away in Settings
    read_aloud: bool = False  # speak answers with the Windows voice


def path() -> Path:
    override = os.environ.get(PATH_ENV)
    return Path(override) if override else Path.home() / ".updraft" / "settings.json"


def load() -> Preferences:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Preferences()
    except (OSError, ValueError):
        return Preferences(
            mode="watch"
        )  # a file that exists but cannot be read: do nothing until it is fixed
    if not isinstance(data, dict):
        return Preferences(mode="watch")
    if data.get("version") != VERSION:
        return Preferences()
    return Preferences(
        mode="drive" if data.get("mode") == "drive" else "watch",  # unclear means do nothing
        read_aloud=data.get("read_aloud") is True,
    )


def save(preferences: Preferences) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = target.with_name(target.name + ".new")
    fresh.write_text(
        json.dumps({**asdict(preferences), "version": VERSION}, indent=2) + "\n", encoding="utf-8"
    )
    fresh.replace(target)  # atomic: a crash leaves the old file or the new one, never half of one
