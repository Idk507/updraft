"""Rule-based safety gate (INV-4, INV-5, INV-7). Rules only; there is no model score that could override them.

``review`` takes the planner's proposed command plus the snapshot it was planned from and returns the command
with ``verdict`` and ``reversibility`` filled in by the rules. Whatever verdict the model claimed is ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from updraft_protocol import Command, Element, UiaSnapshot

# INV-5: words on a control that mean the action cannot be taken back.
IRREVERSIBLE = re.compile(
    r"\b(send|delete|remove|erase|discard|trash|buy|purchase|order|pay|checkout|publish|post|share|transfer|"
    r"submit|install|uninstall|reset|format|overwrite|replace all|sign|confirm|apply|ok|yes|don'?t save)\b",
    re.IGNORECASE,
)
# INV-7: typed values that could become a URL, path, address, script or amount.
RISKY_VALUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a web address", re.compile(r"(https?://|\bwww\.)\S+", re.IGNORECASE)),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("a file path", re.compile(r"([a-zA-Z]:\\|\\\\|%\w+%|\.\.[\\/])\S*")),
    ("an amount of money", re.compile(r"([$€£₹]\s?\d|\b\d+(\.\d+)?\s?(usd|inr|eur|rs)\b)", re.IGNORECASE)),
    (
        "a command or script",
        re.compile(r"\b(powershell|cmd(\.exe)?|curl|invoke-|rm |del |reg add)", re.IGNORECASE),
    ),
)

SAFE_KEYS = frozenset(
    {
        "enter", "tab", "shift+tab", "backspace", "delete", "space", "up", "down", "left", "right",
        "home", "end", "pageup", "pagedown", "ctrl+a", "ctrl+z", "ctrl+y", "ctrl+end", "ctrl+home",
    }
)  # fmt: skip
CONFIRM_KEYS = frozenset({"ctrl+s", "ctrl+enter", "ctrl+n"})
MAX_TEXT = 2000


@dataclass(frozen=True)
class Review:
    command: Command
    reason: str


def _result(command: Command, verdict: str, reversibility: str, reason: str) -> Review:
    updated = command.model_copy(update={"verdict": verdict, "reversibility": reversibility})
    return Review(updated, reason)


def _element(snapshot: UiaSnapshot, eid: str | None) -> Element | None:
    return next((e for e in snapshot.elements if e.eid == eid), None)


def describe(command: Command, snapshot: UiaSnapshot) -> str:
    """What the review pill shows. Built from the command and the control it will hit, never from the model's
    own description, so a model that says "Click Save" while clicking Delete is shown
    as clicking Delete (INV-5).
    """
    if command.kind == "press":
        focused = next((e for e in snapshot.elements if e.focused), None)
        where = f" with {focused.name[:60]!r} focused" if focused is not None and focused.name else ""
        return f"Press {command.args.get('keys', '')}{where}"
    element = _element(snapshot, command.target)
    name = "an unknown control" if element is None else f"{element.type} {element.name[:60]!r}"
    if command.kind == "type":
        text = str(command.args.get("text", ""))
        shown = text if len(text) <= 120 else text[:117] + "..."
        return f"Type {shown!r} into {name}"
    verb = {"click": "Click", "double_click": "Double-click", "scroll": "Scroll"}.get(
        command.kind, command.kind
    )
    return f"{verb} {name}"


def review(command: Command, snapshot: UiaSnapshot, task: str) -> Review:
    kind = command.kind
    if kind == "done":
        return _result(command, "allow", "R0", "no action")

    if kind == "press":
        keys = str(command.args.get("keys", "")).lower().replace(" ", "")
        focused = next((e for e in snapshot.elements if e.focused), None)
        if keys in {"enter", "space"} and focused is not None and IRREVERSIBLE.search(focused.name):
            return _result(command, "confirm", "R2", f"{keys} would activate {focused.name!r}")
        if keys in {"enter", "space"} and (focused is None or focused.type not in {"Edit", "Document"}):
            return _result(command, "confirm", "R2", f"{keys} could press a button that was not identified")
        if keys == "enter" and focused is not None and focused.type == "Edit":
            return _result(command, "confirm", "R2", "enter in a text box can submit a form or dialog")
        if keys in SAFE_KEYS:
            return _result(command, "allow", "R1", "ordinary editing or navigation key")
        if keys in CONFIRM_KEYS:
            return _result(command, "confirm", "R2", f"{keys} can save or send")
        return _result(command, "deny", "R2", f"the key combination {keys!r} is not on the allowed list")

    element = _element(snapshot, command.target)
    if element is None:
        return _result(command, "deny", "R2", "the target is not in the current snapshot")
    if not element.enabled:
        return _result(command, "deny", "R2", f"{element.name!r} is disabled")

    if kind == "scroll":
        return _result(command, "allow", "R0", "scrolling")

    if kind in {"click", "double_click"}:
        if IRREVERSIBLE.search(element.name):
            return _result(command, "confirm", "R2", f"{element.name!r} may not be reversible")
        if not element.name.strip() and element.type in {"Button", "MenuItem", "Hyperlink"}:
            return _result(command, "confirm", "R2", "an unlabelled control: its effect is unknown")
        return _result(command, "allow", "R1", "ordinary click")

    if kind == "type":
        text = str(command.args.get("text", ""))
        if not text or len(text) > MAX_TEXT:
            return _result(command, "deny", "R2", "there is no text to type, or far too much")
        if element.type not in {"Edit", "Document", "ComboBox", "Spinner"}:
            return _result(command, "deny", "R2", f"{element.type} is not a text field")
        for label, pattern in RISKY_VALUES:
            for match in pattern.finditer(text):
                if match.group(0).lower() not in task.lower():
                    return _result(command, "confirm", "R2", f"this would type {label} that you did not give")
        return _result(command, "allow", "R1", "typing into a text field")

    return _result(command, "deny", "R2", f"unknown command kind {kind!r}")
