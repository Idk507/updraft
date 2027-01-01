"""Instant commands (ADR 0012, R5): a few exact phrases that need no model.

Only the planning is skipped. The command built here goes through the same gate, host checks and audit log as
one the model proposed. Anything that is not the whole phrase, word for word, goes to the model.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field

from updraft_protocol import Command, Element, UiaSnapshot, rules
from updraft_protocol.questions import DATE as _DATE
from updraft_protocol.questions import TIME as _TIME

from updraft.planner import Step

_SCROLL = {"scroll down": -3, "scroll up": 3}  # wheel notches, as the planner uses them
_KEYS = {
    "volume up": "volumeup",
    "volume down": "volumedown",
    "mute": "volumemute",
    "unmute": "volumemute",
}
_ALIASES = {"calc": "calculator", "vs code": "vscode", "file explorer": "explorer", "google chrome": "chrome"}
_SITES = {**rules.SITES, "youtube": "youtube.com", "google": "google.com", "github": "github.com"}


def _area(element: Element) -> int:
    left, top, right, bottom = element.bounds
    return max(0, right - left) * max(0, bottom - top)


def _phrase(text: str) -> str:
    return text.strip().rstrip(".!").lower()


def answer(text: str) -> str | None:
    """The reply to a question that needs no look at the screen at all."""
    now, asked = datetime.datetime.now(), _phrase(text).rstrip("?")
    if asked in _TIME:
        return f"It is {now:%H:%M}."
    if asked in _DATE:
        return f"Today is {now:%A, %d %B %Y}."
    return None


@dataclass(frozen=True)
class Instant:
    say: str
    done: str
    kind: str = "open_app"
    args: dict[str, object] = field(default_factory=dict)

    def outcome(self, snapshot: UiaSnapshot) -> str:
        """What to tell the user, given the first look after the command ran."""
        # no window means "opened" would be a guess
        if self.kind == "open_app" and not snapshot.window.hwnd:
            return f"I tried: {self.say.lower()}, but I did not see its window show up."
        return self.done

    def step(self, snapshot: UiaSnapshot, cid: str, *, spoken: bool = False) -> Step | None:
        """The command for this phrase on this screen, or None if the model has to look."""
        target = None
        if self.kind == "scroll":
            pages = [e for e in snapshot.elements if e.type == "Document" and _area(e) > 0]
            if not pages:
                return None
            target = max(pages, key=_area).eid
        in_browser = snapshot.window.process.lower() in rules.BROWSERS
        if self.args.get("keys") == "ctrl+t" and not in_browser:
            return None
        command = Command(
            cid=cid,
            kind=self.kind,  # type: ignore[arg-type]
            args=dict(self.args),
            target=target,
            origin_tags=["USER_VOICE" if spoken else "USER"],
        )
        return Step(command, self.say)


def match(text: str) -> Instant | None:
    """``text`` as an instant command, only when the whole of it is one of the phrases."""
    phrase = _phrase(text)
    if phrase in _SCROLL:
        way = phrase.split()[1]
        return Instant(f"Scrolling {way}", f"Done: scrolled {way}.", "scroll", {"amount": _SCROLL[phrase]})
    if phrase in _KEYS:
        # One key mutes and unmutes, and nothing tells us which it did.
        done = "Toggled mute." if _KEYS[phrase] == "volumemute" else f"Done: {phrase}."
        return Instant(f"Pressing {phrase}", done, "press", {"keys": _KEYS[phrase]})
    if phrase in {"new tab", "open a new tab"}:
        return Instant("Opening a new tab", "Done: new tab.", "press", {"keys": "ctrl+t"})
    verb, _, name = phrase.partition(" ")
    if verb not in {"open", "launch"}:
        return None
    app = _ALIASES.get(name, name)
    if app in rules.KNOWN_APPS:
        return Instant(f"Opening {name}", f"Done: opened {name}.", args={"app": app, "path": ""})
    if name in _SITES:
        args: dict[str, object] = {"app": "chrome", "path": f"https://{_SITES[name]}"}
        return Instant(f"Opening {name}", f"Done: opened {name}.", args=args)
    return None
