"""Shared helpers for Updraft's Claude Code hooks.

Hooks run in exec form (`"command": "python", "args": [...]`), so no shell is involved and they
behave the same on Windows with or without Git Bash. Each hook reads one JSON object from stdin
and either exits 0 silently, prints a JSON decision and exits 0, or exits 2 with a message on stderr.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

# Paths whose changes need the safety suites and a safety-reviewer pass.
SAFETY_PATHS = (
    "host/updraft_host/guard/",
    "host/updraft_host/input/",
    "host/updraft_host/overlay/",
    "host/updraft_host/capture/",
    "engine/updraft/safety/",
    "engine/updraft/speculator/",
    "engine/updraft/router/",
    "docs/safety-invariants.md",
)

# Files that define protocol v1; a change to the spec and the shared models must move together.
PROTOCOL_PATHS = (
    "docs/protocol/",
    "shared/updraft_protocol/",
)


def read_input() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def project_dir() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())).resolve()


def rel_path(file_path: str) -> str:
    """Return a forward-slash path relative to the project, or the normalised input if outside it."""
    if not file_path:
        return ""
    p = Path(file_path)
    try:
        p = p.resolve()
        return p.relative_to(project_dir()).as_posix()
    except (ValueError, OSError):
        return file_path.replace("\\", "/")


def matches_any(path: str, prefixes: tuple[str, ...]) -> bool:
    low = path.lower()
    return any(low.startswith(prefix.lower()) for prefix in prefixes)


def emit(payload: dict[str, Any]) -> NoReturn:
    print(json.dumps(payload))
    sys.exit(0)


def pre_tool_decision(decision: str, reason: str) -> NoReturn:
    """decision: 'allow' | 'deny' | 'ask'."""
    emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        }
    )


def add_context(event: str, text: str) -> NoReturn:
    emit({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}})


def block(reason: str) -> NoReturn:
    """Top-level block used by UserPromptSubmit, PostToolUse and Stop."""
    emit({"decision": "block", "reason": reason})


def first_match(patterns: list[tuple[str, str]], text: str) -> str | None:
    for pattern, reason in patterns:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return reason
    return None
