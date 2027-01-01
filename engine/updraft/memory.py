"""What the user asked Updraft to remember (ADR 0011), in one readable file on this laptop.

Only the user's own typed "remember ..." writes here: never the model, a page, a file or a voice transcript.
The planner gets a fact only when it shares a word with the task, as data, and the safety gate never reads it.
The safety rules refuse every step that reaches the file or ``.updraft``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from updraft_protocol.questions import FORGET as _FORGET
from updraft_protocol.questions import FORGET_ALL as ALL
from updraft_protocol.questions import MEMORY as ASKS
from updraft_protocol.questions import REMEMBER as _REMEMBER
from updraft_protocol.questions import is_memory_edit
from updraft_protocol.questions import words as _words

MAX_FACTS = 100
MAX_FACT = 200  # characters
MAX_GIVEN = 5  # facts handed to the planner for one task

SECRET = re.compile(
    r"passw|passcode|\botp\b|\bcvv\b|api.?key|secret(?!ar(?:y|ies|iat))|token|private key"
    r"|\bssn\b|aadhaar"
    r"|passphrase|\bpwd\b|credential|\blogin is\b|recovery (?:phrase|code)|AIza|github_pat_|xox[bp]-|\beyJ"
    r"|nvapi-|\bsk-|\bgh[pousr]_|\bAKIA",
    re.IGNORECASE,
)
# "pin" is also something done to the taskbar. Only that wording is let through, and never beside a number:
# any other mention of a PIN is treated as one being told.
_PIN = re.compile(r"\bpins?(?:\b|(?=code|number|no\b|[\d_]))", re.IGNORECASE)
# "pin" must be where a verb goes, and the words up to the place may not read like a PIN being told.
_PINNING = re.compile(
    r"(?:^\s*|\b(?:please|i|you|and|then|to)\s+)pins?\s+"
    r"(?:(?!(?:is|are|was|for|number|no|code|zero|one|two|three|four|five|six|seven|eight|nine)\b)[\w.'+-]+\s+){1,5}?"
    r"(?:to\s+(?:(?:the|my)\s+)?(?:taskbar|start|quick access|desktop)|on top)\b",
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
    rest = text if len(re.findall(r"\d", text)) >= 3 else _PINNING.sub(" ", text)
    # Only the PIN check sees the shortened text: nothing else may be cut out before it is looked for.
    return bool(SECRET.search(text) or _PIN.search(rest)) or _LONG_NUMBER.search(numbers) is not None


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


def _shown(fact: str) -> str:
    return "(a line that looks like a secret)" if secret(fact) else fact


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _lines(self) -> list[str]:
        """The file as it is. An unreadable one raises, so it is never taken for empty and written over."""
        try:
            return self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def _all(self) -> list[str]:
        found = [line[2:].strip()[:MAX_FACT] for line in self._lines() if line.startswith("- ")]
        return [fact for fact in found if fact]

    def facts(self) -> list[str]:
        # A line kept under an older, looser rule is left in the file but never read out or sent (INV-9).
        return [fact for fact in self._all() if not secret(fact)][:MAX_FACTS]

    def _save(
        self, facts: list[str], *, everything: bool = False, forgotten: list[str] | None = None
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        gone = set(forgotten or ())
        notes = [  # the user's own, kept, and what ``facts`` holds back unless it is forgotten
            line
            for line in self._lines()
            if not line.startswith("- ")
            or (not everything and secret(line[2:].strip()) and line[2:].strip()[:MAX_FACT] not in gone)
        ]
        lines = [*notes, *(f"- {fact}" for fact in facts if not secret(fact))]
        new.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        os.replace(new, self.path)

    def edits(self, text: str) -> bool:
        """``text`` is about what is remembered, so it is not a task."""
        return is_memory_edit(text, self._all)  # a held-back line can still be forgotten, here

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
            held = len(self._all()) - len(facts)
            note = f"\n({held} more look like secrets, so I do not read them out.)" if held else ""
            if not facts and held:
                return note.strip()
            if not facts:
                return "I don't remember anything yet. Type: remember my projects are in D:\\Work"
            return "I remember:\n" + "\n".join(f"- {fact}" for fact in facts) + note
        if not (remember or forget or word in ALL):
            return None
        if remember and word.startswith(("remember to ", "please remember to ")):
            return None  # a reminder or a task, not a fact
        if spoken:
            return "I only change what I remember when you type it."
        if word in ALL:
            self._save([], everything=True)
            return "Done. I forgot everything you asked me to remember."
        if remember:
            return self._add(" ".join(remember.group(1).split()))
        assert forget is not None
        facts = self._all()
        wanted = _words(forget.group(1))
        found = [fact for fact in facts if wanted and wanted <= _words(fact)]
        if not found:
            return None  # "forget this wifi network" is a task
        if len(found) > 1:
            meant = _meant(forget.group(1), found)
            if meant is None:
                listed = "\n".join(f"- {_shown(fact)}" for fact in found)
                return (
                    f"More than one thing matches, so I forgot nothing:\n{listed}\n"
                    "Say which one, for example: forget " + _shown(found[0])
                )
            found = [meant]
        self._save([fact for fact in facts if fact not in found], forgotten=found)
        return "Forgotten:\n" + "\n".join(f"- {_shown(fact)}" for fact in found)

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
