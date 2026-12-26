"""What the user asked Updraft to remember (ADR 0011), in one readable file on this laptop.

Only the user's own typed "remember ..." writes here: never the model, a page, a file or a voice transcript.
The planner gets a fact only when it shares a word with the task, as data, and the safety gate never reads it.
The safety rules refuse every step that reaches the file or ``.updraft``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

MAX_FACTS = 100
MAX_FACT = 200  # characters
MAX_GIVEN = 5  # facts handed to the planner for one task

_SECRET = re.compile(
    r"passw|passcode|\bpin\b|\botp\b|\bcvv\b|api.?key|secret|token|private key|\bssn\b|aadhaar"
    r"|passphrase|\bpwd\b|credential|\blogin is\b|recovery (?:phrase|code)|AIza|github_pat_|xox[bp]-|\beyJ"
    r"|nvapi-|\bsk-|\bgh[pousr]_|\bAKIA|(?:\d[ -]?){9,}",
    re.IGNORECASE,
)
_COMMON = frozenset(
    "a an and are am as at be for from in is it its me my of on or our the to with i you your this that "
    "open show find please can what where when do does new use go up".split()
)
_REMEMBER = re.compile(
    r"(?:please\s+)?remember(?=[\s:])\s*(?:that\s+|this\s*:\s*|:\s*)?(.+)", re.IGNORECASE | re.DOTALL
)
_FORGET = re.compile(r"(?:please\s+)?forget\s+(?:that\s+|about\s+)?(.+)", re.IGNORECASE)
_ASKS = {"what do you remember", "what do you remember about me", "show memory", "show my memory"}
_ALL = {"forget everything", "forget all", "clear memory", "clear your memory"}


def _words(text: str) -> set[str]:
    found = re.findall(r"[^\W_]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found if w not in _COMMON}


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _lines(self) -> list[str]:
        """The file as it is. An unreadable one raises, so it is never taken for empty and written over."""
        try:
            return self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def facts(self) -> list[str]:
        lines = self._lines()
        found = [line[2:].strip()[:MAX_FACT] for line in lines if line.startswith("- ")]
        return [fact for fact in found if fact][:MAX_FACTS]

    def _save(self, facts: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        notes = [line for line in self._lines() if not line.startswith("- ")]  # the user's own, kept
        lines = [*notes, *(f"- {fact}" for fact in facts)]
        new.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        os.replace(new, self.path)

    def relevant(self, task: str) -> list[str]:
        """The facts sharing a word with the task, best first. Nothing else is sent to the model."""
        asked = _words(task)
        try:
            facts = self.facts()
        except (OSError, UnicodeError):
            return []
        scored = [(len(asked & _words(fact)), fact) for fact in facts]
        scored.sort(key=lambda pair: -pair[0])
        return [fact for score, fact in scored if score][:MAX_GIVEN]

    def command(self, text: str, *, spoken: bool) -> str | None:
        """The reply if ``text`` is about memory itself, or None if it is a task for the model."""
        try:
            return self._command(text, spoken=spoken)
        except (OSError, UnicodeError):
            return f"I could not read or write the memory file, so nothing changed: {self.path}"

    def _command(self, text: str, *, spoken: bool) -> str | None:
        said = text.strip()
        word = said.rstrip(".!?").lower()
        remember, forget = _REMEMBER.fullmatch(said), _FORGET.fullmatch(said.rstrip(".!"))
        if word in _ASKS:
            facts = self.facts()
            if not facts:
                return "I don't remember anything yet. Type: remember my projects are in D:\\Work"
            return "I remember:\n" + "\n".join(f"- {fact}" for fact in facts)
        if not (remember or forget or word in _ALL):
            return None
        if remember and word.startswith(("remember to ", "please remember to ")):
            return None  # a reminder or a task, not a fact
        if spoken:
            return "I only change what I remember when you type it."
        if word in _ALL:
            self._save([])
            return "Done. I forgot everything you asked me to remember."
        if remember:
            return self._add(" ".join(remember.group(1).split()))
        assert forget is not None
        wanted = _words(forget.group(1))
        facts = self.facts()
        kept = [fact for fact in facts if not (wanted and wanted <= _words(fact))]
        if len(kept) == len(facts):
            return None  # "forget this wifi network" is a task
        self._save(kept)
        return "Forgotten:\n" + "\n".join(f"- {fact}" for fact in facts if fact not in kept)

    def _add(self, fact: str) -> str:
        if _SECRET.search(fact):
            return "I don't keep passwords, keys or long numbers."
        if len(fact) > MAX_FACT:
            return f"That is too long to remember. Keep it under {MAX_FACT} characters."
        facts = self.facts()
        if fact.lower() in (f.lower() for f in facts):
            return "I already remember that."
        if len(facts) >= MAX_FACTS:
            return f"I can only keep {MAX_FACTS} things. Ask me to forget one first."
        self._save([*facts, fact])
        return f"Saved. I will remember: {fact}"
