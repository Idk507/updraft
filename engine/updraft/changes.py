"""What is different on the screen since the step before, in a few lines for the planner.

Everything named here comes from the screen: the planner prompt shows it as data (INV-7).
"""

from __future__ import annotations

import json
from collections import Counter

from updraft_protocol import Element, UiaSnapshot

MAX_NAMED = 6  # how many controls each line names
NOTHING = "nothing visible changed"


def _label(element: Element) -> str:
    return f"{element.type} {json.dumps(element.name[:60], ensure_ascii=False)}"


def _some(labels: list[str]) -> str:
    more = f" and {len(labels) - MAX_NAMED} more" if len(labels) > MAX_NAMED else ""
    return ", ".join(labels[:MAX_NAMED]) + more


def describe(before: UiaSnapshot | None, now: UiaSnapshot) -> list[str]:
    """Lines saying what changed, ``[NOTHING]`` if nothing did, or none if there is nothing to compare."""
    if before is None or not (before.window.hwnd or now.window.hwnd):
        return []
    if before.window.hwnd != now.window.hwnd:
        return [f"another window is in front now: {now.window.process or 'none'}"]
    lines = []
    if before.window.title != now.window.title:
        lines.append(f"the window's title is now {json.dumps(now.window.title[:100], ensure_ascii=False)}")
    old, new = Counter(map(_label, before.elements)), Counter(map(_label, now.elements))
    if appeared := list((new - old).elements()):
        lines.append(f"appeared: {_some(appeared)}")
    if gone := list((old - new).elements()):
        lines.append(f"gone: {_some(gone)}")
    # Only controls whose label is unique in both looks can be paired up.
    was = {_label(e): e for e in before.elements if old[_label(e)] == 1}
    pairs = [(was[_label(e)], e) for e in now.elements if new[_label(e)] == 1 and _label(e) in was]
    if edited := [_label(b) for a, b in pairs if a.value != b.value]:
        lines.append(f"new value: {_some(edited)}")
    if switched := [_label(b) for a, b in pairs if a.enabled != b.enabled]:
        lines.append(f"enabled or greyed out: {_some(switched)}")
    if focused := [_label(b) for a, b in pairs if b.focused and not a.focused]:
        lines.append(f"focus is now on: {_some(focused)}")
    if not lines and [e.bounds for e in before.elements] != [e.bounds for e in now.elements]:
        lines.append("the same controls, in other places (it scrolled or moved)")
    return lines or [NOTHING]
