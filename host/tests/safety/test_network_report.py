"""The network report: one fixed script, nothing from the model, nothing that identifies the PC."""

import io
import shutil
import subprocess
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host.tools import system
from updraft_protocol import rules

pytestmark = pytest.mark.safety

SNAP = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


@pytest.mark.parametrize(
    "word",
    ["MacAddress", "PermanentAddress", "IPAddress", "Get-NetIP", "show profile", "key=clear", "SSID", "ipify",
     "Invoke-WebRequest", "Invoke-RestMethod", ".Name,"],
)  # fmt: skip
def test_inv9_the_script_never_asks_for_keys_or_addresses(word: str) -> None:
    assert word.lower() not in system._NETWORK.lower()


def test_inv4_only_the_fixed_script_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    class Done:
        def __init__(self, argv: list[str], stdout: io.BytesIO, **kwargs: Any) -> None:
            ran.append(argv)
            stdout.write(b"Connection: Wi-Fi")

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(subprocess, "Popen", Done)
    monkeypatch.setattr(shutil, "which", lambda name: "pwsh")
    assert system.report("network", lambda: None) == "Connection: Wi-Fi"
    assert ran[0][-1] == system._NETWORK


def test_inv7_the_network_report_needs_no_card_until_the_task_is_tainted() -> None:
    command = p.Command(cid="c1", kind="system_info", args={"topic": "network"})
    assert rules.review(command, SNAP, "am I connected").command.verdict == "allow"
    assert rules.review(command, SNAP, "am I connected", tainted=True).command.verdict == "confirm"
