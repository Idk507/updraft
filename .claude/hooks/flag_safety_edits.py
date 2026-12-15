"""PostToolUse note: when Claude edits safety-critical code, remind it of the invariants and the review step."""

from __future__ import annotations

from _common import SAFETY_PATHS, add_context, matches_any, read_input, rel_path


def main() -> None:
    data = read_input()
    path = rel_path(str((data.get("tool_input") or {}).get("file_path", "")))
    if not path or not matches_any(path, SAFETY_PATHS):
        return
    add_context(
        "PostToolUse",
        f"{path} is safety-critical. Check the change against docs/safety-invariants.md (INV-1 to INV-12), "
        "add or update a test named after the invariant it protects, and run the `safety-reviewer` subagent "
        "before you report the task as done. The Stop hook will run the safety suites.",
    )


if __name__ == "__main__":
    main()
