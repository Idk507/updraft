"""Only one Updraft at a time. Opening it again brings the running one's bar back.

Two copies would fight over the hotkey and over the guard's pause event (one name per Windows session).
A lock file decides who is first. A named pipe (QLocalServer) carries one of two words from a later copy:
"show" or "settings". Nothing else can be asked for.
"""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstance:
    def __init__(self, directory: Path | None = None, name: str = "") -> None:
        folder = directory or Path.home() / ".updraft"
        folder.mkdir(parents=True, exist_ok=True)
        self._name = name or f"updraft-show-{getpass.getuser()}"
        self._lock = QLockFile(str(folder / "updraft.lock"))
        self._lock.setStaleLockTime(0)  # held for as long as the app runs; a dead owner is still detected
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        return bool(self._lock.tryLock(100))

    def ask(self, *, settings: bool = False) -> None:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(1000):
            socket.write(b"settings" if settings else b"show")
            socket.waitForBytesWritten(1000)
            socket.waitForDisconnected(3000)  # the other side hangs up once it has read the word

    def listen(self, show: Callable[[], None], settings: Callable[[], None]) -> None:
        """Call ``show`` or ``settings`` when another Updraft was started and asked for that."""
        QLocalServer.removeServer(self._name)
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

        def connected() -> None:
            socket = server.nextPendingConnection()
            if socket is None:
                return
            answered: list[bool] = []

            def read() -> None:  # never waits: this runs on the Qt thread, next to the Stop button
                if answered or not socket.bytesAvailable():
                    return
                answered.append(True)
                word = bytes(socket.read(16).data())
                socket.disconnectFromServer()
                (settings if word == b"settings" else show)()

            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(read)
            read()

        server.newConnection.connect(connected)
        if not server.listen(self._name):
            print(f"updraft: a second launch will not be noticed ({server.errorString()})", file=sys.stderr)
        self._server = server

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()
