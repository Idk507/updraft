"""PreToolUse guard for file edits.

- Denies edits to secrets, signing material and .git internals.
- Asks before edits to Claude Code's own guardrails (settings, hooks) and to the safety invariants,
  so Claude cannot quietly weaken the checks that protect the user.
- Asks before a protocol change on one side only, reminding that both sides and the spec move together.
"""

from __future__ import annotations

import re

from _common import PROTOCOL_PATHS, matches_any, pre_tool_decision, read_input, rel_path

DENY = [
    (r"(^|/)\.env(\..*)?$", "Editing .env files is blocked (INV-9). Use .env.example with placeholders."),
    (r"(^|/)secrets/", "Editing secrets/ is blocked (INV-9)."),
    (r"\.(pfx|pem|key|snk|p12)$", "Editing keys and certificates is blocked (INV-9)."),
    (r"^installer/signing/", "Editing signing configuration is blocked. Ask the user."),
    (r"(^|/)\.git/", "Editing .git internals is blocked."),
]

ASK = [
    (r"^\.claude/(settings(\.local)?\.json|hooks/)", "This edits Claude Code's own guardrails. Confirm the change does not weaken a check."),
    (r"^docs/safety-invariants\.md$", "This edits the safety invariants. Confirm with the user before changing a non-negotiable."),
]


def main() -> None:
    data = read_input()
    tool_input = data.get("tool_input") or {}
    path = rel_path(str(tool_input.get("file_path") or tool_input.get("notebook_path") or ""))
    if not path:
        return

    for pattern, reason in DENY:
        if re.search(pattern, path, flags=re.IGNORECASE):
            pre_tool_decision("deny", reason)

    for pattern, reason in ASK:
        if re.search(pattern, path, flags=re.IGNORECASE):
            pre_tool_decision("ask", reason)

    if matches_any(path, PROTOCOL_PATHS):
        pre_tool_decision(
            "ask",
            "Protocol v1 file. A message change must update docs/protocol/protocol-v1.md, "
            "shared/updraft_protocol/, its fixture and round-trip test together (skill /new-protocol-message).",
        )


if __name__ == "__main__":
    main()
