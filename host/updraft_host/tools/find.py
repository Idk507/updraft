"""Finding a file by name and date in the user's own Desktop, Documents, Downloads and Pictures.

Read-only, names and dates only: no file is opened. Links and junctions are never followed, so the search
cannot leave those folders, and it stops after a time budget. The time is checked between entries, so one
slow answer from a disk can still run past it. What it returns is text other people may have
written, so the caller treats it as outside text (INV-7).
"""

from __future__ import annotations

import heapq
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from updraft_protocol.rules import FILE_KINDS

MAX_RESULTS = 25
BUDGET_S = 10.0
_HIDDEN = 0x2  # FILE_ATTRIBUTE_HIDDEN
_SKIPPED = frozenset({"node_modules", "__pycache__", "$recycle.bin"})


@dataclass(frozen=True, order=True)
class Found:
    modified: float
    path: Path
    size: int
    folder: bool


def _words(name: str) -> list[str]:
    return name.lower().replace("_", " ").replace("-", " ").split()


def search(
    places: Sequence[Path],
    name: str,
    kind: str,
    days: int,
    check: Callable[[], None],
    budget_s: float = BUDGET_S,
) -> tuple[list[Found], int, bool]:
    """The newest matches, how many there were in all, and whether everything was looked at.

    ``name``: every word of it has to be in the file's name. ``kind``: a key of ``FILE_KINDS``, or "".
    ``days``: only what changed in this many days, or 0 for any age."""
    wanted, endings = _words(name), FILE_KINDS.get(kind, ())
    since = time.time() - days * 86400 if days else 0.0
    until = time.monotonic() + budget_s
    newest: list[Found] = []  # a heap, so the oldest of the kept ones goes first
    total, waiting = 0, []
    seen: set[str] = set()
    for place in places:
        real = os.path.normcase(os.path.abspath(place))
        # A folder that is itself a link leads somewhere else.
        if real not in seen and os.path.normcase(os.path.realpath(place)) == real and place.is_dir():
            seen.add(real)
            waiting.append(str(place))
    waiting.reverse()
    complete, unread = True, False
    while waiting and complete:
        check()
        try:
            entries = os.scandir(waiting.pop())
        except OSError:
            unread = True
            continue
        with entries:
            for entry in entries:
                check()
                if time.monotonic() >= until:
                    complete = False
                    break
                if entry.name.startswith((".", "~$")) or entry.name.lower() in _SKIPPED:
                    continue
                try:
                    if entry.is_symlink() or entry.is_junction():
                        continue
                    info = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if getattr(info, "st_file_attributes", 0) & _HIDDEN:
                    continue
                key = os.path.normcase(os.path.abspath(entry.path))
                if key in seen:  # one of the places lies inside another
                    continue
                seen.add(key)
                if is_dir:
                    waiting.append(entry.path)
                lower = entry.name.lower()
                if (
                    info.st_mtime < since
                    or not all(word in lower for word in wanted)
                    or (kind == "folder" and not is_dir)
                    or (endings and (is_dir or not lower.endswith(endings)))
                ):
                    continue
                total += 1
                found = Found(info.st_mtime, Path(entry.path), info.st_size, is_dir)
                heapq.heappush(newest, found)
                if len(newest) > MAX_RESULTS:
                    heapq.heappop(newest)
    return sorted(newest, reverse=True), total, complete and not waiting and not unread
