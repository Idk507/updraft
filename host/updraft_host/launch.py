"""How Updraft starts its other processes, from source and from the packaged .exe.

From source they are ``python -m <module>``. Packaged, there is no python.exe: the install folder holds
``Updraft.exe`` (the app, no console) and ``UpdraftWorker.exe`` (guard, engine and key check, picked by its
first argument). The worker is a console program because it talks over stdin and stdout.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROLES = {
    "guard": "updraft_host.guard",
    "engine": "updraft.server",
    "key-check": "updraft.tools.key_check",
}


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def worker(role: str) -> list[str]:
    module = ROLES[role]
    if frozen():
        return [str(Path(sys.executable).with_name("UpdraftWorker.exe")), role]
    return [sys.executable, "-m", module]


def flags() -> int:
    """Creation flags for a worker. Packaged, a console program would otherwise open a black window."""
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if frozen() else 0


def app() -> list[str]:
    return [sys.executable] if frozen() else [sys.executable, "-m", "updraft_host"]
