"""Words about Updraft itself: questions about its records, the time or the date, and changes to what it
remembers. The engine answers them without the model and they are not tasks, so typing one leaves a paused
task as it was. Host and engine must agree on which words these are."""

import re
from collections.abc import Callable, Iterable

HISTORY = {"history", "show history", "show my history"}
TODAY = {"what did you do today", "what have you done today"}
FIND = re.compile(r"(?:find|search) in (?:my )?history:?\s+(?:for\s+)?(.+)", re.IGNORECASE | re.DOTALL)
ROUTINES = {"list routines", "list my routines", "show routines", "show my routines"}
MEMORY = {"what do you remember", "what do you remember about me", "show memory", "show my memory"}
TIME = {"what time is it", "what is the time", "what's the time"}
DATE = {"what is the date", "what's the date", "what day is it", "what is today's date"}
UNDO = {"undo", "undo that"}  # the host alone answers these: the model never sees them


def is_question(text: str) -> bool:
    said = text.strip().rstrip(".!?")
    return said.lower() in HISTORY | TODAY | ROUTINES | MEMORY | TIME | DATE or bool(FIND.fullmatch(said))


def is_undo(text: str) -> bool:
    return text.strip().rstrip(".!").lower() in UNDO


REMEMBER = re.compile(
    r"(?:please\s+)?remember(?=[\s:])\s*(?:that\s+|this\s*:\s*|:\s*)?(.+)", re.IGNORECASE | re.DOTALL
)
FORGET = re.compile(r"(?:please\s+)?forget\s+(?:that\s+|about\s+)?(.+)", re.IGNORECASE)
FORGET_ALL = {"forget everything", "forget all", "clear memory", "clear your memory"}
_COMMON = frozenset(
    "a an and are am as at be for from in is it its me my of on or our the to with i you your this that "
    "open show find please can what where when do does new use go up".split()
)


def words(text: str) -> set[str]:
    """The words of ``text`` that tell one remembered fact from another."""
    found = re.findall(r"[^\W_]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found if w not in _COMMON}


def is_memory_edit(text: str, facts: Callable[[], Iterable[str]]) -> bool:
    """``text`` changes what is remembered. "remember to ..." and a "forget ..." that matches no fact are
    tasks for the model."""
    said = text.strip()
    word = said.rstrip(".!?").lower()
    if word in FORGET_ALL:
        return True
    if REMEMBER.fullmatch(said):
        return not word.startswith(("remember to ", "please remember to "))
    forget = FORGET.fullmatch(said.rstrip(".!"))
    if forget is None:
        return False
    wanted = words(forget.group(1))
    try:
        return bool(wanted) and any(wanted <= words(fact) for fact in facts())
    except (OSError, UnicodeError):
        return True  # the engine answers that the file could not be read
