"""Instant commands (ADR 0012, R5): a few exact phrases that need no model.

Only the planning is skipped. The command built here goes through the same gate, host checks and audit log as
one the model proposed. Anything that is not the whole phrase, word for word, goes to the model.
"""

from __future__ import annotations

from dataclasses import dataclass

from updraft_protocol import Command, Element, UiaSnapshot, rules

from updraft.planner import Step

_SCROLL = {"scroll down": -3, "scroll up": 3}  # wheel notches, as the planner uses them


def _area(element: Element) -> int:
    left, top, right, bottom = element.bounds
    return max(0, right - left) * max(0, bottom - top)


@dataclass(frozen=True)
class Instant:
    say: str
    done: str
    app: str = ""  # to open; empty for a scroll
    amount: int = 0

    def outcome(self, snapshot: UiaSnapshot) -> str:
        """What to tell the user, given the first look after the command ran."""
        if self.app and not snapshot.window.hwnd:  # no window means "opened" would be a guess
            return f"I started {self.app}, but I did not see its window show up."
        return self.done

    def step(self, snapshot: UiaSnapshot, cid: str, *, spoken: bool = False) -> Step | None:
        """The command for this phrase on this screen, or None if the model has to look."""
        origin = ["USER_VOICE" if spoken else "USER"]
        if self.app:
            args = {"app": self.app, "path": ""}
            return Step(Command(cid=cid, kind="open_app", args=args, origin_tags=origin), self.say)
        pages = [e for e in snapshot.elements if e.type == "Document" and _area(e) > 0]
        if not pages:
            return None
        command = Command(
            cid=cid,
            kind="scroll",
            args={"amount": self.amount},
            target=max(pages, key=_area).eid,
            origin_tags=origin,
        )
        return Step(command, self.say)


def match(text: str) -> Instant | None:
    """``text`` as an instant command, only when the whole of it is one of the phrases."""
    phrase = text.strip().rstrip(".!").lower()
    if phrase in _SCROLL:
        way = phrase.split()[1]
        return Instant(f"Scrolling {way}", f"Done: scrolled {way}.", amount=_SCROLL[phrase])
    verb, _, app = phrase.partition(" ")
    if verb in {"open", "launch"} and app in rules.KNOWN_APPS:
        return Instant(f"Opening {app}", f"Done: opened {app}.", app=app)
    return None
