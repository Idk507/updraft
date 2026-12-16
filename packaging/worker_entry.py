"""Entry point of UpdraftWorker.exe: the guard, the engine or the key check, picked by the first argument."""

import sys
from pathlib import Path


def main() -> int:
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    config = ["--config", str(Path(sys._MEIPASS) / "config.toml")]  # type: ignore[attr-defined]
    if role == "guard":
        from updraft_host.guard.__main__ import main as guard

        return int(guard())
    if role == "engine":
        from updraft.server import main as engine

        return engine(config)
    if role == "key-check":
        from updraft.tools.key_check import main as key_check

        return key_check(config)
    print("This program is started by Updraft.exe.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
