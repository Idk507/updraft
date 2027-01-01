"""Saved routines: a name for the words of a task that worked, in one readable file on this laptop.

Only the user's typing saves, runs or forgets one: never the model, a page or a voice transcript (INV-7).
Running one only puts its words in place of the name. They are planned and gated like any typed task.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from updraft_protocol.questions import FORGET_ALL, HISTORY, MEMORY, TODAY, UNDO
from updraft_protocol.questions import ROUTINES as _LIST

from updraft import instant, memory

MAX_ROUTINES = 50
MAX_WORDS = 2000  # characters

# Only with the word routine: "save that as draft" and "save that as my new resume" are tasks about a file.
_NAME = r"(\w[\w '-]{0,39})"
_SAVE = re.compile(
    rf"(?:please )?(?:save (?:that as )?routine (?:called |named )?{_NAME}"
    rf"|save that as a routine (?:called|named) {_NAME}|save that as my {_NAME} routine)",
    re.IGNORECASE,
)
_FORGET = re.compile(r"(?:please\s+)?forget (?:the )?routine (.+)", re.IGNORECASE)
_VERBS = re.compile(r"(?:run|save|forget|remember|list|find|search)\b", re.IGNORECASE)


def _key(name: str) -> str:
    return " ".join(name.split()).rstrip(".!").lower()


def _taken(name: str) -> bool:
    """The name already does something when typed by itself."""
    key = _key(name)
    fixed = {"continue", "resume"} | _LIST | HISTORY | TODAY | MEMORY | UNDO | FORGET_ALL
    return key in fixed or bool(_VERBS.match(key) or instant.match(key) or instant.answer(key))


class Routines:
    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> dict[str, str]:
        """As ``_all``, without what an older, looser rule kept: never listed or run (INV-9)."""
        return {n: w for n, w in self._all().items() if not memory.secret(" ".join(f"{n} {w}".split()))}

    def _all(self) -> dict[str, str]:
        """Name -> words. ``- name: words``; the lines of longer words follow, two spaces in."""
        try:
            lines = self.path.read_text(encoding="utf-8").split("\n")
        except FileNotFoundError:
            return {}
        found: dict[str, str] = {}
        name = ""
        for line in lines:
            if line.startswith("- ") and ": " in line:
                name, _, words = line[2:].partition(": ")
                found[name] = words
            elif line.startswith("  ") and name:
                found[name] += f"\n{line[2:]}"
            else:
                name = ""
        return found

    def _write(self, routines: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        kept, inside = [], False  # the user's own lines, which are no routine
        old = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
        for line in old:
            inside = (line.startswith("- ") and ": " in line) or (inside and line.startswith("  "))
            if not inside:
                kept.append(f"{line}\n")
        text = "".join(f"- {name}: " + words.replace("\n", "\n  ") + "\n" for name, words in routines.items())
        new.write_text("".join(kept) + text, encoding="utf-8")
        os.replace(new, self.path)

    def save(self, name: str, words: str) -> str:
        words = "\n".join(words.strip().splitlines())
        if _taken(name):
            return f"{name!r} already means something to me. Pick another name."
        if memory.secret(" ".join(f"{name} {words}".split())):
            return "I don't keep passwords, keys or long numbers, so I did not save that."
        if len(words) > MAX_WORDS:
            return "That task is too long to save."
        routines = self._all()  # held-back ones stay in the file
        kept = {n: w for n, w in routines.items() if _key(n) != _key(name)}
        if len(kept) >= MAX_ROUTINES:
            return f"I can only keep {MAX_ROUTINES} routines. Forget one first."
        self._write({**kept, name: words})
        how = "Saved as a routine" if len(kept) == len(routines) else "Saved over the old routine"
        return f"{how}. Type: run {name}\nIt does: {words}"

    def expand(self, text: str) -> str | None:
        """The words of the routine that typed ``text`` names, whole and exact, or None."""
        try:
            routines = {_key(name): words for name, words in self.all().items()}
        except (OSError, UnicodeError):
            return None
        said = _key(text)
        return routines.get(said) or routines.get(said.removeprefix("run "))

    def command(self, text: str, last: str, *, follow_up: bool = False) -> str | None:
        """The reply if typed ``text`` is about routines, or None. ``last`` is the last typed task that
        worked. In a paused task the words belong to that task, so saving goes to the model."""
        said = " ".join(text.split()).rstrip(".!?")
        save, forget = None if follow_up else _SAVE.fullmatch(said), _FORGET.fullmatch(said)
        try:
            if said.lower() in _LIST:
                lines = [f"- {name}: {' '.join(words.split())}" for name, words in self.all().items()]
                return "\n".join(["Your routines:", *lines]) if lines else "You have no routines yet."
            if save:
                if not last:
                    return (
                        "There is nothing to save as a routine: the last task did not work or was not typed."
                    )
                return self.save(next(filter(None, save.groups())), last)
            if forget:
                routines = self._all()
                kept = {n: w for n, w in routines.items() if _key(n) != _key(forget.group(1))}
                if len(kept) == len(routines):
                    return f"You have no routine called {forget.group(1)!r}."
                self._write(kept)
                return f"Forgotten: {forget.group(1)}"
        except (OSError, UnicodeError):
            return f"I could not read or write the routines file, so nothing changed: {self.path}"
        return None
