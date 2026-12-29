"""What the user asked Updraft to remember (ADR 0011), in one readable file on this laptop.

Only the user's own typed "remember ..." writes here: never the model, a page, a file or a voice transcript.
The planner gets a fact only when it shares a word with the task, as data, and the safety gate never reads it.
The safety rules refuse every step that reaches the file or ``.updraft``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from updraft_protocol.questions import MEMORY as ASKS

MAX_FACTS = 100
MAX_FACT = 200  # characters
MAX_GIVEN = 5  # facts handed to the planner for one task

SECRET = re.compile(
    r"passw|passcode|\botp\b|\bcvv\b|api.?key|secret(?!ar(?:y|ies|iat))|token|private key"
    r"|\bssn\b|aadhaar"
    r"|passphrase|\bpwd\b|credential|\blogin is\b|recovery (?:phrase|code)|AIza|github_pat_|xox[bp]-|\beyJ"
    r"|nvapi-|\bsk-|\bgh[pousr]_|\bAKIA"
    # "pin" is also something done to the taskbar: only with a number, or said as one that is kept
    r"|\bpins?\b(?:\s+(?:for|of|to)(?:\s+\w+){1,3}?)?\s*(?:is|was|are|[:=#,-])?\s*\d{3,}"
    r"|\d{3,}\s+(?:is|as)\s+(?:(?:my|the|a|our)\s+)?(?:\w+\s+)?pin\b"
    r"|\bpin\s*(?:is\b|was\b|[:=]|code\b|number\b|no\b)"
    r"|\b(?:atm|upi|card|debit|credit|bank|phone|sim|security|door|gate)\s+pin\b|\bmy\s+pin\b",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(r"(?:\d[ -]?){9,}")  # a card, account, phone or identity number
# A time, and a date written year first, are not such a number. Only whole ones standing on their own are
# set aside: digits that carry on into them are still counted.
_TIME = re.compile(r"(?<![\d:])(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\d:])")
_DATE = re.compile(
    r"(?<![\d-])(?<!\d )(?:19|20)\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d-])(?! \d)"
)


def secret(text: str) -> bool:
    """``text`` looks like a password, a key or a long number: it is not kept (INV-9)."""
    numbers = _DATE.sub("(date)", _TIME.sub("(time)", text))
    return SECRET.search(text) is not None or _LONG_NUMBER.search(numbers) is not None


_COMMON = frozenset(
    "a an and are am as at be for from in is it its me my of on or our the to with i you your this that "
    "open show find please can what where when do does new use go up".split()
)
_REMEMBER = re.compile(
    r"(?:please\s+)?remember(?=[\s:])\s*(?:that\s+|this\s*:\s*|:\s*)?(.+)", re.IGNORECASE | re.DOTALL
)
_FORGET = re.compile(r"(?:please\s+)?forget\s+(?:that\s+|about\s+)?(.+)", re.IGNORECASE)
ALL = {"forget everything", "forget all", "clear memory", "clear your memory"}


def _words(text: str) -> set[str]:
    found = re.findall(r"[^\W_]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found if w not in _COMMON}


def _meant(said: str, found: list[str]) -> str | None:
    """Of several facts that share the words, the one clearly meant: typed out whole, or the only one
    about the user's own ("my birthday", not "my sister's birthday"). Otherwise None: delete nothing."""
    phrase = " ".join(said.split()).rstrip(".!").lower()
    whole = [fact for fact in found if fact.rstrip(".!").lower() == phrase]
    if len(whole) == 1:
        return whole[0]
    if not phrase.startswith("my "):
        return None
    own = [fact for fact in found if re.search(rf"(?<!\w){re.escape(phrase)}(?![\w'])", fact.lower())]
    return own[0] if len(own) == 1 else None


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
        if word in ASKS:
            facts = self.facts()
            if not facts:
                return "I don't remember anything yet. Type: remember my projects are in D:\\Work"
            return "I remember:\n" + "\n".join(f"- {fact}" for fact in facts)
        if not (remember or forget or word in ALL):
            return None
        if remember and word.startswith(("remember to ", "please remember to ")):
            return None  # a reminder or a task, not a fact
        if spoken:
            return "I only change what I remember when you type it."
        if word in ALL:
            self._save([])
            return "Done. I forgot everything you asked me to remember."
        if remember:
            return self._add(" ".join(remember.group(1).split()))
        assert forget is not None
        facts = self.facts()
        wanted = _words(forget.group(1))
        found = [fact for fact in facts if wanted and wanted <= _words(fact)]
        if not found:
            return None  # "forget this wifi network" is a task
        if len(found) > 1:
            meant = _meant(forget.group(1), found)
            if meant is None:
                listed = "\n".join(f"- {fact}" for fact in found)
                return (
                    f"More than one thing matches, so I forgot nothing:\n{listed}\n"
                    "Say which one, for example: forget " + found[0]
                )
            found = [meant]
        self._save([fact for fact in facts if fact not in found])
        return "Forgotten:\n" + "\n".join(f"- {fact}" for fact in found)

    def _add(self, fact: str) -> str:
        if secret(fact):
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
