"""Questions about Updraft's own records, the time or the date. The engine answers them without the model
and they change nothing, so asking one leaves a paused task as it was. Host and engine must agree on which
words these are."""

import re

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
