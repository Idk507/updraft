"""Stop hook: if safety-critical files changed since the last verified state, run the safety suites.

Blocks the stop (so Claude keeps working) when a safety test fails. Skips when nothing relevant
changed, when the diff was already verified, or when this Stop was itself caused by the hook.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

from _common import SAFETY_PATHS, block, matches_any, project_dir, read_input


def git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=project_dir(), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout if out.returncode == 0 else ""


def changed_files() -> list[str]:
    files: list[str] = []
    for line in git("status", "--porcelain").splitlines():
        if len(line) > 3:
            files.append(line[3:].strip().strip('"').split(" -> ")[-1].replace("\\", "/"))
    return files


def run(cmd: list[str], cwd: Path, timeout: int) -> tuple[bool, str]:
    try:
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"Timed out after {timeout}s: {' '.join(cmd)}"
    except OSError as exc:
        return True, f"Skipped ({exc})"
    tail = (res.stdout + res.stderr).strip().splitlines()[-40:]
    return res.returncode == 0, "\n".join(tail)


def main() -> None:
    data = read_input()
    if data.get("stop_hook_active"):
        return

    relevant = [f for f in changed_files() if matches_any(f, SAFETY_PATHS)]
    if not relevant:
        return

    root = project_dir()
    digest = hashlib.sha256(git("diff", "HEAD", "--", *relevant).encode()).hexdigest()
    marker = root / ".claude" / ".cache" / "last_safety_verified"
    if marker.exists() and marker.read_text().strip() == digest:
        return

    failures: list[str] = []
    suites = [s for s in ("host/tests/safety", "engine/tests/safety") if (root / s).exists()]

    if suites and shutil.which("uv"):
        ok, out = run(["uv", "run", "--no-sync", "pytest", *suites, "-q", "-x", "-m", "not desktop"], root, 540)
        if not ok:
            failures.append(f"Safety suites failed ({', '.join(suites)}):\n{out}")

    if failures:
        block(
            "Safety-critical files changed (" + ", ".join(relevant[:8]) + ") and safety tests fail. "
            "Fix them before finishing; do not weaken the tests.\n\n" + "\n\n".join(failures)
        )

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(digest)


if __name__ == "__main__":
    main()
