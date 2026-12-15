"""PostToolUse formatter: ruff format + ruff check --fix on edited Python files.

Never blocks. If ruff still reports problems after auto-fix, they are passed back to Claude as context.
"""

from __future__ import annotations

import shutil
import subprocess

from _common import add_context, project_dir, read_input, rel_path


def run(cmd: list[str], timeout: int = 45) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, cwd=project_dir(), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def main() -> None:
    data = read_input()
    path = rel_path(str((data.get("tool_input") or {}).get("file_path", "")))
    if not path.endswith(".py") or not (project_dir() / path).exists():
        return

    uv = shutil.which("uv")
    if uv and (project_dir() / ".venv").exists():
        prefix = [uv, "run", "--no-sync", "ruff"]
    elif shutil.which("ruff"):
        prefix = ["ruff"]
    else:
        return

    run([*prefix, "format", path])
    result = run([*prefix, "check", "--fix", path])
    if result is not None and result.returncode != 0 and result.stdout.strip():
        add_context("PostToolUse", f"ruff still reports issues in {path}:\n{result.stdout.strip()[:2000]}")


if __name__ == "__main__":
    main()
