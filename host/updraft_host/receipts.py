"""Receipts: what the host saw happen to each command of a task (scope-controls.md stage S2).

The model's closing text is a claim. This is the record the host adds to it, built only from what was
dispatched and what came back. A line says the kind of step and its target, never typed text, file content, a
search query or a whole command line. Names of files and controls are untrusted: each is flattened to one line
and shown as inline code, so it stays inert in the Markdown answer view and cannot add a line of its own.
"""

from __future__ import annotations

import enum
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from updraft_protocol import Command, Element, UiaSnapshot, rules

from updraft_host.tools import redact

MAX_LINES = 8
MAX_NAME = 60
NOTHING_RAN = "No action was run."
TROUBLE = "**Not every step succeeded.**"
HEADING = "**What I did**"
_PROGRAM = re.compile(r"[A-Za-z][\w-]{0,30}(\.\w{1,4})?")
# The model writing our heading itself: its list must not pass for the host's.
_OWN_HEADING = re.compile(r"^[\W_]*what i did[\W_]*$", re.IGNORECASE | re.MULTILINE)
_FENCE = re.compile(r"(`{3,}|~{3,})(.*)")
# Words that claim something was done. A plain answer to a question needs no note under it.
_CLAIM = re.compile(
    r"\b(done|created|wrote|written|typed|opened|deleted|removed|moved|renamed|copied|saved|sent|installed|"
    r"pulled|downloaded|started|stopped|closed|clicked|added|updated|changed|replaced)\b",
    re.IGNORECASE,
)


class Outcome(enum.Enum):
    DONE = "done"
    FAILED = "failed"
    REFUSED = "refused"
    DECLINED = "declined by you"
    UNANSWERED = "not run (no answer)"
    INTERRUPTED = "interrupted (unknown)"
    UNFINISHED = "did not finish (unknown)"
    NOT_RUN = "not run"


def outcome_of(status: str, detail: str) -> Outcome:
    """What an ``action.result`` status means. A stop that arrived mid-command leaves the effect unknown."""
    if status == "ok":
        return Outcome.DONE
    if status == "blocked":
        code = detail.partition(":")[0]
        return {"paused": Outcome.INTERRUPTED, "stale": Outcome.NOT_RUN}.get(code, Outcome.REFUSED)
    return Outcome.FAILED


def _name(text: str) -> str:
    """An untrusted name as one short inline code span, or "" if nothing printable is left."""
    flat = " ".join(text.split())
    flat = "".join(c for c in flat if not unicodedata.category(c).startswith("C"))
    flat = redact(flat).replace("`", "'").strip()
    if len(flat) > MAX_NAME:  # keep both ends: a file's ending says what it is
        half = (MAX_NAME - 3) // 2
        flat = f"{flat[:half]}...{flat[-half:]}"
    return f"`{flat}`" if flat else ""


def _words(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def describe(command: Command, snapshot: UiaSnapshot) -> str:
    args = command.args
    path = str(args.get("path") or "")
    match command.kind:
        case "shell":
            words = str(args.get("command", "")).split()
            program = words[0] if words and _PROGRAM.fullmatch(words[0]) else ""
            return _words("run a terminal command", _name(program))
        case "write_file":
            return _words("write file", _name(path))
        case "make_folder":
            return _words("create folder", _name(path))
        case "open_app" if rules.is_web_address(path):
            try:
                site = urlsplit(path).hostname or ""
            except ValueError:
                site = ""
            return _words("open", _name(site), "in Chrome")
        case "open_app":
            opened = _words("open app", _name(str(args.get("app", ""))))
            return _words(opened, "with", _name(path)) if path else opened
        case "compose_email":
            return _words("open an email draft in", _name(str(args.get("service", ""))))
        case "list_folder":
            return _words("list folder", _name(path))
        case "find_files":
            return "look for a file by name"
        case "wait":
            return "wait"
        case "switch_window":
            window = next((w for w in snapshot.windows if w.wid == command.target), None)
            return _words("switch to", _name(window.process) if window else "another window")
        case "browse":
            url = str(args.get("url") or "")
            if not url:
                return "search the web"
            try:
                host = urlsplit(url).hostname or ""  # the rest of an address can carry data
            except ValueError:
                host = ""
            return _words("open web page", _name(host))
        case "system_info":
            topic = str(args.get("topic", ""))
            return _words("check the laptop's", topic if topic in rules.SYSTEM_TOPICS else "state")
        case "press":
            keys = str(args.get("keys", "")).lower().replace(" ", "")
            known = keys in rules.SAFE_KEYS or keys in rules.CONFIRM_KEYS | rules.BROWSER_KEYS
            return f"press {keys}" if known else "press a key combination"
        case _:
            pass
    verb = {
        "click": "click",
        "double_click": "double-click",
        "right_click": "right-click",
        "hover": "point at",
        "type": "type into",
        "scroll": "scroll",
        "drag": "drag",
    }.get(command.kind, "act on")
    element = next((e for e in snapshot.elements if e.eid == command.target), None)
    if element is None:
        return f"{verb} an unknown control"
    if command.kind == "drag":
        to = next((e for e in snapshot.elements if e.eid == command.args.get("to")), None)
        onto = _label(to) if to is not None else "an unknown control"
        return _words("drag", _label(element), "onto", onto)
    return _words(verb, _label(element))


def _label(element: Element) -> str:
    # Some text boxes are named after what is in them.
    label = "" if element.value and element.name == element.value else _name(element.name)
    kind = element.type if element.type.isalpha() else "control"
    return _words(kind, label)


def _close_fence(text: str) -> str:
    """Close a code block the model left open, so that the list after it is not shown as code."""
    open_mark = ""
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip(" "))
        found = _FENCE.match(line.lstrip(" "))
        if found is None or indent > 3:
            continue
        mark, rest = found.groups()
        if not open_mark:
            if indent == 0 and not (mark[0] == "`" and "`" in rest):
                open_mark = mark
        elif mark[0] == open_mark[0] and len(mark) >= len(open_mark) and not rest.strip():
            open_mark = ""
    return f"{text}\n{open_mark}" if open_mark else text


@dataclass
class Receipt:
    cid: str
    what: str
    outcome: Outcome | None = None  # None: still waiting for the card, the user's hands or the result
    dispatched: bool = False
    dragged: tuple[str, str] | None = None  # type and name of what a drag picks up, if it has a name
    nowhere: bool = False  # a drag onto a control that was not on the screen


@dataclass
class Receipts:
    """The receipts of one task, kept across "continue". Used from the Qt thread only."""

    items: list[Receipt] = field(default_factory=list)

    def add(self, command: Command, snapshot: UiaSnapshot) -> None:
        receipt = Receipt(command.cid, describe(command, snapshot))
        if command.kind == "drag":
            source = next((e for e in snapshot.elements if e.eid == command.target), None)
            if source is not None and source.name.strip():  # ids are numbered afresh with every look
                receipt.dragged = (source.type, source.name)
            receipt.nowhere = all(e.eid != command.args.get("to") for e in snapshot.elements)
        self.items.append(receipt)

    def _open(self, cid: str) -> Receipt | None:
        # Command ids start again after "continue", so the newest unsettled one is meant.
        return next((r for r in reversed(self.items) if r.cid == cid and r.outcome is None), None)

    def dispatched(self, cid: str) -> None:
        receipt = self._open(cid)
        if receipt is not None:
            receipt.dispatched = True

    def settle(self, cid: str, outcome: Outcome) -> None:
        receipt = self._open(cid)
        if receipt is not None:
            receipt.outcome = outcome

    def close(self) -> None:
        """The task stops here: whatever has no result either never started or ended nobody knows how."""
        for receipt in self.items:
            if receipt.outcome is None:
                receipt.outcome = Outcome.INTERRUPTED if receipt.dispatched else Outcome.NOT_RUN

    @property
    def troubled(self) -> bool:
        moved: set[tuple[str, str]] = set()
        for r in self.items:
            if r.outcome is Outcome.DONE:
                if r.dragged:
                    moved.add(r.dragged)
            elif not (r.outcome is Outcome.REFUSED and r.nowhere and r.dragged in moved):
                return True  # a refused drag to nowhere, after the same thing was dropped, changes nothing
        return False

    @property
    def worth_showing(self) -> bool:
        """False when there is nothing but steps that never started, as in Watch-only."""
        return any(r.outcome is not Outcome.NOT_RUN for r in self.items)

    def _lines(self) -> list[str]:
        counts: dict[tuple[str, Outcome | None], int] = {}
        for r in self.items:
            counts[r.what, r.outcome] = counts.get((r.what, r.outcome), 0) + 1
        groups = list(counts)
        shown = groups
        if len(groups) > MAX_LINES:  # what did not succeed is the last thing to leave out
            first = sorted(groups, key=lambda g: g[1] is Outcome.DONE)[: MAX_LINES - 1]
            shown = [g for g in groups if g in first]
        lines = []
        for what, outcome in shown:
            times = f" (x{counts[what, outcome]})" if counts[what, outcome] > 1 else ""
            lines.append(f"- {what}: {(outcome or Outcome.INTERRUPTED).value}{times}")
        left = [g for g in groups if g not in shown]
        if left:
            steps = sum(counts[g] for g in left)
            bad = sum(counts[g] for g in left if g[1] is not Outcome.DONE)
            note = f", {bad} of them without success" if bad else ""
            lines.append(f"- {steps} more steps not listed{note}")
        return lines

    def answer(self, model_text: str, *, own: bool = False) -> str:
        """The Markdown the user sees: any trouble first, the model's words, then the host's own record.
        ``own``: the engine wrote the text itself, so it is no claim that needs the "nothing ran" note."""
        parts = [TROUBLE] if self.troubled else []
        if model_text.strip():
            said = _OWN_HEADING.sub("The model's own list, not checked:", model_text.strip())
            parts.append(_close_fence(said))
        ran = any(r.dispatched for r in self.items)
        if not own and not ran and (self.items or _CLAIM.search(model_text)):
            parts.append(NOTHING_RAN)
        if self.items:
            parts.append(HEADING + "\n\n" + "\n".join(self._lines()))
        return "\n\n".join(parts)
