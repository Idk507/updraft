"""The read-only laptop reports, and commands that may run for minutes."""

import shutil
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host.input.executor import Precondition
from updraft_host.input.gate import DispatchRefused
from updraft_host.tools import ToolRunner, system
from updraft_protocol import rules

SNAP = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


def review(kind: str, task: str = "help", tainted: bool = False, **args: Any) -> rules.Review:
    return rules.review(p.Command(cid="c1", kind=kind, args=args), SNAP, task, tainted=tainted)


@pytest.mark.parametrize("topic", ["performance", "storage"])
def test_a_laptop_report_needs_no_confirm(topic: str) -> None:
    assert review("system_info", topic=topic).command.verdict == "allow"


@pytest.mark.safety
def test_inv7_after_reading_untrusted_text_even_a_report_asks() -> None:
    assert review("system_info", tainted=True, topic="storage").command.verdict == "confirm"


@pytest.mark.safety
@pytest.mark.parametrize("topic", ["", "passwords", "performance; whoami", "../"])
def test_inv4_only_the_two_known_reports_exist(topic: str) -> None:
    assert review("system_info", topic=topic).command.verdict == "deny"


@pytest.mark.safety
@pytest.mark.parametrize(
    "line",
    [
        "cmdkey /list",
        "vaultcmd /listcreds:'Windows Credentials'",
        "python -c \"import keyring; print(keyring.get_password('Updraft','nvidia-api-key'))\"",
        "[Environment]::GetEnvironmentVariable('NVIDIA_API_KEY','User')",
        "$env:nvidia_api_key",
        "Get-Content ~\\.updraft\\settings.json",
        'Set-Content $HOME/.updraft/settings.json \'{"mode":"drive"}\'',
        "dir C:\\Users\\someone\\.updraft",
        "Get-StoredCredential -Target Updraft",
    ],
)
def test_inv9_commands_that_reach_for_the_saved_key_are_refused(line: str) -> None:
    assert review("shell", command=line).command.verdict == "deny"


@pytest.mark.parametrize(
    "line",
    [
        "docker pull nginx",
        "Get-Content notes.txt",
        "dir UpdraftWorkspace",
        "git clone https://github.com/a/b.updraft-demo",
    ],
)
def test_ordinary_commands_are_not_caught_by_the_key_rule(line: str) -> None:
    assert review("shell", command=line).command.verdict != "deny"


@pytest.mark.safety
def test_inv9_writing_into_updrafts_own_folder_is_refused() -> None:
    verdict = review("write_file", path="../.updraft/settings.json", content="{}").command.verdict
    assert verdict == "deny"


def test_storage_report_ranks_folders_by_size(tmp_path: Path) -> None:
    (tmp_path / "Videos").mkdir()
    (tmp_path / "Videos" / "big.bin").write_bytes(b"x" * 300_000_000)
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes" / "small.txt").write_bytes(b"x" * 10)
    text = system.storage(lambda: None, home=tmp_path, budget_s=10)
    assert "Videos: 0.3 GB" in text
    assert text.index("Videos") < text.index("Notes")


def test_a_scan_that_runs_out_of_time_says_so(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    size, complete = system.measure(tmp_path, lambda: None, deadline=time.monotonic() - 1)
    assert (size, complete) == (0, False)


@pytest.mark.safety
def test_inv2_a_storage_scan_stops_when_the_task_is_stopped(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()

    def paused() -> None:
        raise DispatchRefused("paused", "stopped")

    with pytest.raises(DispatchRefused):
        system.storage(paused, home=tmp_path, budget_s=10)


def shell(line: str) -> p.Command:
    return p.Command(cid="c1", kind="shell", args={"command": line}, verdict="confirm", reversibility="R2")


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
def test_an_approved_command_reports_what_it_is_doing(tmp_path: Path) -> None:
    seen: list[str] = []
    runner = ToolRunner(tmp_path, lambda: None, timeout_s=1, progress=seen.append)
    out = runner.run(shell("'pulling layer 1'; Start-Sleep 5; 'finished'"), approved=True)
    assert "finished" in out  # it outlived the limit for commands that were not confirmed
    assert any(line.startswith("Running for") and "pulling layer 1" in line for line in seen)


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
def test_an_approved_command_still_has_a_time_limit(tmp_path: Path) -> None:
    runner = ToolRunner(tmp_path, lambda: None, approved_timeout_s=2)
    with pytest.raises(Precondition, match="still running after 2 s"):
        runner.run(shell("Start-Sleep 30"), approved=True)


@pytest.mark.safety
@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
def test_inv3_stop_ends_a_long_command_within_a_second(tmp_path: Path) -> None:
    started = time.monotonic()
    pressed: list[float] = []

    def check() -> None:
        if time.monotonic() - started > 3:
            pressed.append(time.monotonic()) if not pressed else None
            raise DispatchRefused("paused", "stopped")

    runner = ToolRunner(tmp_path, check)
    with pytest.raises(DispatchRefused):
        runner.run(shell("Start-Sleep 6; New-Item late.txt"), approved=True)
    assert time.monotonic() - pressed[0] < 1.5
    time.sleep(4)
    assert not (tmp_path / "late.txt").exists()


@pytest.mark.safety
@pytest.mark.parametrize(
    "line", ["gc ..\\UPDRAF~1\\settings.json", "gci .. -Force -Filter .upd*", "dir ~/.updr?ft"]
)
def test_inv9_short_names_and_wildcards_for_the_settings_folder_are_refused(line: str) -> None:
    verdict = review("shell", command=line).command.verdict
    assert verdict == "deny"


@pytest.mark.safety
def test_inv9_a_key_cut_in_half_by_the_progress_window_is_not_shown(tmp_path: Path) -> None:
    from updraft_host.tools import _progress_line

    key = "nvapi-" + "A" * 60
    body = ("x" * 100 + "\n") + key + "B" * 4060
    path = tmp_path / "out"
    path.write_bytes(body.encode())
    with path.open("rb") as tail:
        line = _progress_line(tail, len(body), 5)
    assert "AAAA" not in line


@pytest.mark.safety
def test_inv7_progress_text_cannot_reorder_what_the_bar_shows(tmp_path: Path) -> None:
    from updraft_host.tools import _progress_line

    body = "safe \u202eexe.txt\u200b done\n".encode()
    path = tmp_path / "out"
    path.write_bytes(body)
    with path.open("rb") as tail:
        assert _progress_line(tail, len(body), 5) == "Running for 5s: safe exe.txt done"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
def test_inv2_nothing_keeps_writing_after_a_command_has_finished(tmp_path: Path) -> None:
    line = "Start-Process ping -ArgumentList '-n','60','127.0.0.1' -NoNewWindow; 'started'"
    started = time.monotonic()
    out = ToolRunner(tmp_path, lambda: None).run(shell(line), approved=True)
    assert "started" in out
    assert time.monotonic() - started < 15
    import subprocess

    listed = subprocess.run(  # noqa: S603
        [
            shutil.which("powershell") or "",
            "-NoProfile",
            "-Command",
            "@(Get-CimInstance Win32_Process -Filter \"Name='PING.EXE'\" | "
            "Where-Object CommandLine -like '*-n 60 127.0.0.1*').Count",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert listed.stdout.strip() == "0"
