"""Host-side handle on the guard process."""

from __future__ import annotations

import contextlib
import subprocess
import threading
from collections.abc import Callable

from updraft_host import launch


class GuardError(RuntimeError):
    pass


class GuardClient:
    def __init__(self, on_paused: Callable[[str], None], on_died: Callable[[], None]) -> None:
        """Both callbacks run on a reader thread; marshal to the UI thread yourself."""
        self._on_paused = on_paused
        self._on_died = on_died
        self._ready = threading.Event()
        self._armed = threading.Event()
        self._error = ""
        self._closing = False
        self._process = subprocess.Popen(  # noqa: S603 - fixed argv, our own program
            launch.worker("guard"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
            creationflags=launch.flags(),
        )
        threading.Thread(target=self._read, daemon=True).start()
        if not self._ready.wait(10) or self._error:
            self.close()
            raise GuardError(self._error or "the guard process did not start")

    def _read(self) -> None:
        assert self._process.stdout is not None
        for raw in self._process.stdout:
            word, _, rest = raw.strip().partition(" ")
            if word == "ready":
                self._ready.set()
            elif word == "armed":
                self._armed.set()
            elif word == "paused":
                self._on_paused(rest)
            elif word == "error":
                self._error = rest
                self._ready.set()
        self._ready.set()
        if not self._closing:
            self._on_died()

    def _send(self, word: str) -> None:
        stdin = self._process.stdin
        if stdin is None or self._process.poll() is not None:
            raise GuardError("the guard process is not running")
        try:
            stdin.write(word + "\n")
            stdin.flush()
        except OSError as exc:
            raise GuardError("the guard process is not running") from exc

    def arm(self) -> None:
        """Clear the pause event and start watching for the user's input. Raises unless the guard confirms."""
        self._armed.clear()
        self._send("arm")
        if not self._armed.wait(2):
            raise GuardError("the guard did not confirm it is armed")

    def disarm(self) -> None:
        with contextlib.suppress(GuardError):
            self._send("disarm")

    def close(self) -> None:
        self._closing = True
        with contextlib.suppress(GuardError):
            self._send("quit")
        try:
            self._process.wait(3)
        except subprocess.TimeoutExpired:
            self._process.kill()
