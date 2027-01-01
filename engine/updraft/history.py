"""What Updraft did: one line per finished task, in a file on this laptop.

Shown to the user and never given to the planner: a result can quote a page (INV-7). Words that look like a
password or a key are not kept (INV-9). The safety rules refuse every step that reaches the file.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from updraft_protocol.questions import FIND as _FIND
from updraft_protocol.questions import HISTORY as ASKS
from updraft_protocol.questions import TODAY

from updraft.memory import secret

MAX_ENTRIES = 500
MAX_SHOWN = 20
MAX_TEXT = 300  # characters kept of the user's words and of the result


@dataclass(frozen=True)
class Entry:
    at: str  # local time, ISO
    task: str
    ok: bool
    result: str

    def line(self) -> str:
        when = self.at[:16].replace("T", " ")
        return f"- {when}, {'done' if self.ok else 'failed'}: {self.task}" + (
            f" ({self.result})" if self.result else ""
        )


def _parse(line: str) -> Entry | None:
    try:
        entry = Entry(**json.loads(line))
    except (ValueError, TypeError):
        return None
    texts = (entry.at, entry.task, entry.result)
    return entry if all(isinstance(text, str) for text in texts) else None


class History:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _lines(self) -> list[str]:
        try:
            return self.path.read_text(encoding="utf-8", errors="replace").split("\n")
        except FileNotFoundError:
            return []

    def entries(self) -> list[Entry]:
        """Oldest first. A line that cannot be read is skipped."""
        found = [entry for entry in map(_parse, self._lines()) if entry is not None]
        # An entry kept under an older, looser rule is not shown (INV-9).
        return [
            replace(entry, result="") if secret(entry.result) else entry
            for entry in found
            if not secret(entry.task)
        ]

    def add(self, task: str, *, ok: bool, result: str) -> None:
        """Never raises: a task must not fail because it could not be written down."""
        task, result = " ".join(task.split()), " ".join(result.split())  # checked as it is stored
        if secret(task):
            return
        result = "" if secret(result) else result[:MAX_TEXT]
        now = datetime.datetime.now().isoformat(timespec="seconds")
        entry = Entry(now, task[:MAX_TEXT], ok, result)
        try:
            lines = [line for line in self._lines() if line.strip()]
            lines = [*lines, json.dumps(asdict(entry))][-MAX_ENTRIES:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            new = self.path.with_suffix(".tmp")
            new.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
            os.replace(new, self.path)
        except OSError as exc:
            print(f"history not written: {type(exc).__name__}", file=sys.stderr)

    def command(self, text: str) -> str | None:
        """The reply if ``text`` asks about past tasks, or None if it is a task for the model."""
        said = text.strip().rstrip(".!?")
        word, find = said.lower(), _FIND.fullmatch(said)
        if word not in ASKS | TODAY and not find:
            return None
        try:
            found = self.entries()
        except OSError:
            return f"I could not read the history file: {self.path}"
        if word in TODAY:
            today = datetime.date.today().isoformat()
            found = [entry for entry in found if entry.at.startswith(today)]
        elif find:
            wanted = find.group(1).lower().split()
            found = [e for e in found if all(w in f"{e.task} {e.result}".lower() for w in wanted)]
        if not found:
            return "I found nothing in the history." if find else "I have not finished any task yet."
        head = f"The last {MAX_SHOWN} of {len(found)}:" if len(found) > MAX_SHOWN else "Here is what I did:"
        return "\n".join([head, *(entry.line() for entry in reversed(found[-MAX_SHOWN:]))])
