"""SessionStart: give Claude the current phase, gate status and branch, so it never works blind."""

from __future__ import annotations

import subprocess

from _common import add_context, project_dir, read_input


def main() -> None:
    read_input()
    root = project_dir()
    parts: list[str] = []

    status = root / "docs" / "STATUS.md"
    if status.exists():
        lines = status.read_text(encoding="utf-8").splitlines()[:60]
        parts.append("Current project status (docs/STATUS.md):\n" + "\n".join(lines))

    try:
        branch = subprocess.run(
            ["git", "branch", "--show-current"], cwd=root, capture_output=True, text=True, timeout=10
        ).stdout.strip()
        if branch:
            parts.append(f"Git branch: {branch}")
    except (OSError, subprocess.TimeoutExpired):
        pass

    parts.append(
        "Reminders: Watch-only mode on the host; Drive mode and live benchmarks only in the VM. "
        "Run `safety-reviewer` on any change to Control, Input or engine/updraft/safety."
    )
    add_context("SessionStart", "\n\n".join(parts))


if __name__ == "__main__":
    main()
