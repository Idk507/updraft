"""Entry point of Updraft.exe, the windowed app."""

import ctypes
import os
import sys
from pathlib import Path


def main() -> int:
    # A windowed .exe has no console: stdout and stderr are None. What Updraft prints can contain task text, so
    # it goes nowhere; errors go to a small log file.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - open for the life of the app
    elif hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # started with its output piped, by a test
    if sys.stderr is None:
        log = Path.home() / ".updraft" / "logs" / "errors.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > 1_000_000:
            log.unlink()
        sys.stderr = log.open("a", encoding="utf-8", buffering=1)

    from updraft_host.__main__ import main as run

    # PyInstaller points Windows' DLL search at our install folder, and programs we start (PowerShell, Chrome,
    # VS Code) would inherit that. Our own DLLs are loaded by now, so put it back to normal.
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    return run()


if __name__ == "__main__":
    sys.exit(main())
