"""One Updraft at a time."""

import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from updraft_host.instance import SingleInstance

LATER_COPY = """
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from updraft_host.instance import SingleInstance
app = QCoreApplication([])
copy = SingleInstance(Path(sys.argv[1]), sys.argv[2])
if copy.acquire():
    sys.exit(3)
copy.ask(settings=sys.argv[3] == "settings")
"""


def test_a_second_updraft_is_refused_and_can_ask_for_the_bar_or_settings(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    name = f"updraft-test-{os.getpid()}"
    first = SingleInstance(tmp_path, name)
    assert first.acquire()
    asked: list[str] = []
    first.listen(lambda: asked.append("show"), lambda: asked.append("settings"))
    try:
        for word in ("show", "settings"):
            other = subprocess.Popen([sys.executable, "-c", LATER_COPY, str(tmp_path), name, word])  # noqa: S603
            deadline = time.monotonic() + 30
            while other.poll() is None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            assert other.poll() == 0, "the later copy was not refused, or never finished"
        assert asked == ["show", "settings"]
    finally:
        first.release()
    again = SingleInstance(tmp_path, name)
    assert again.acquire()
    again.release()
