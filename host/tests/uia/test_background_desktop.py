"""Background mode against the real fixture app: the controls react and no input event is sent."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from updraft_protocol import Command, Element

pytestmark = [
    pytest.mark.desktop,
    pytest.mark.skipif(os.environ.get("UPDRAFT_DESKTOP") != "1", reason="set UPDRAFT_DESKTOP=1"),
]

APP = Path(__file__).parents[2] / "fixture" / "app.py"


@pytest.fixture
def app() -> Iterator[subprocess.Popen[bytes]]:
    process = subprocess.Popen([sys.executable, str(APP)])  # noqa: S603
    yield process
    process.kill()
    process.wait()


def test_click_tick_and_fill_without_the_pointer(app: subprocess.Popen[bytes]) -> None:
    import uiautomation as auto
    from updraft_host.input.executor import Executor
    from updraft_host.input.gate import DispatchGate
    from updraft_host.uia import windows
    from updraft_host.uia.actions import Background
    from updraft_host.uia.live import LiveUia

    window = auto.WindowControl(searchDepth=1, Name="Updraft Fixture")
    assert window.Exists(15)
    hwnd, pid = window.NativeWindowHandle, window.ProcessId  # a venv's python.exe starts a child
    assert windows.focus(hwnd, lambda: None)
    uia = LiveUia()

    def no_input(events: Sequence[Any]) -> None:
        pytest.fail("SendInput was used")

    gate = DispatchGate(
        overlay_can_take_focus=lambda: False, agent_may_act=lambda: True, pause_state=lambda: False
    )

    def do(kind: Any, name: str, **args: Any) -> None:
        snapshot = uia.snapshot(hwnd, "Updraft Fixture", "python.exe")
        element = next(e for e in snapshot.elements if e.name == name)
        hands = Executor(
            gate, pid, uia.focus_is_password, send=no_input, background=Background(uia.runtime_id)
        )
        hands.run(Command(cid="c", kind=kind, target=element.eid, verdict="allow", args=args), element)
        time.sleep(0.3)

    def seen(name: str) -> Element:
        return next(e for e in uia.snapshot(hwnd, "", "").elements if e.name == name)

    do("click", "Save")
    assert seen("Status").value == "saved"
    do("click", "Subscribe")
    assert seen("Subscribe").value == "checked"
    do("type", "Name", text="Ada")
    assert seen("Name").value == "Ada"
    do("click", "Open dialog")  # modal: the call returns, and the dialog is there once
    assert auto.WindowControl(searchDepth=2, Name="Confirm").Exists(5)
