"""Putting back the version of a file that Updraft replaced.

``ToolRunner`` saves a copy of every file before it replaces it and notes it in ``index.jsonl``. Only the host
reads that index, and only the latest entry is ever offered: no model, page or engine message can name a copy
or a file to restore. The index is still a file on disk, so every entry is checked again before it is used.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Change:
    original: Path
    copy: Path
    saved: str = ""  # when the copy was made, for the card


def latest(folder: Path) -> Change | None:
    """The newest entry of the index, or None. A line cut off by a crash is skipped. An index that is there
    but cannot be read raises ``OSError``: that is not "nothing to undo"."""
    try:
        lines = (folder / "index.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return None
    for line in reversed(lines):
        try:
            record = json.loads(line)
            original, copy = record["original"], record["copy"]
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if isinstance(original, str) and isinstance(copy, str):
            return Change(Path(original), Path(copy), _when(record.get("time")))
    return None


def compact(folder: Path) -> None:
    """Drop the entries whose copy has been pruned."""
    index, new = folder / "index.jsonl", folder / "index.tmp"
    kept = []
    for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            copy = Path(json.loads(line)["copy"])
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if (folder / copy.name).is_file():
            kept.append(f"{line}\n")
    new.write_text("".join(kept), encoding="utf-8")
    os.replace(new, index)


def _when(stamp: object) -> str:
    try:
        return f"{datetime.strptime(str(stamp), '%Y%m%d-%H%M%S'):%d %b %Y %H:%M}"
    except ValueError:
        return ""


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def refusal(change: Change, folder: Path, roots: Sequence[Path]) -> str:
    """Why this entry must not be restored, or "". The file has to be in the work folder or one of the user's
    own folders, reached without any link or junction, and the copy has to be one of our own."""
    original, copy = change.original, change.copy
    if str(original).startswith("\\\\") or str(copy).startswith("\\\\"):
        return "it names a network path"
    try:
        if not _same(copy.resolve(), folder.resolve() / copy.name) or not copy.is_file():
            return "the saved copy is gone (copies are kept for 30 days)"
        if not original.is_absolute() or not _same(original.resolve(), Path(os.path.abspath(original))):
            return f"there is a link on the way to {original}"
        if not any(original.is_relative_to(root) for root in roots):
            return f"{original} is not in the work folder or your own folders"
        if any(part.lower() == ".updraft" for part in original.parts):
            return "Updraft's own folder is only yours to change"
        if original.is_dir():
            return f"{original} is a folder now"
    except (OSError, ValueError):
        return "it could not be checked"
    return ""
