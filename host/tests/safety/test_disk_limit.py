"""A terminal command cannot fill the user's disk.

Every command here is bounded by itself (at most about 30 MB), so a broken guard cannot fill this disk.
"""

import sys
from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host.input.executor import Precondition
from updraft_host.tools import ToolRunner

pytestmark = [pytest.mark.safety, pytest.mark.skipif(sys.platform != "win32", reason="job objects")]

# 15 files of 2 MB, slowly enough to be watched; "done" is only reached if nothing stopped it
COPIES = (
    '[IO.File]::WriteAllBytes("$PWD\\src.bin", [byte[]]::new(2000000)); '
    "1..14 | ForEach-Object { Copy-Item src.bin \"copy$_.bin\"; Start-Sleep -Milliseconds 200 }; 'done'"
)


def runner(folder: Path, **limits: Any) -> ToolRunner:
    return ToolRunner(folder, lambda: None, home=folder, timeout_s=30, approved_timeout_s=30, **limits)


def shell(line: str, verdict: str = "allow", reversibility: str = "R1") -> p.Command:
    return p.Command(
        cid="c1", kind="shell", args={"command": line}, verdict=verdict, reversibility=reversibility
    )


def test_a_command_reading_its_own_output_cannot_fill_the_disk(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("TODO: something to do in this line of the notes\n" * 4000)
    # -First bounds the runaway at about 10 MB, should the guard ever fail
    line = (
        "Select-String -Path *.txt -Pattern TODO | Select-Object -First 200000 | "
        "ForEach-Object Line | Out-File todos.txt"
    )
    with pytest.raises(Precondition, match="more than 2 MB"):
        runner(tmp_path, max_written=2_000_000).run(shell(line), approved=False)


def test_copies_count_and_the_user_is_told_why_it_stopped(tmp_path: Path) -> None:
    seen: list[str] = []
    tools = runner(tmp_path, max_written=5_000_000, progress=seen.append)
    with pytest.raises(Precondition) as stopped:
        tools.run(shell(COPIES), approved=False)
    assert str(stopped.value) == (
        "I stopped the command because it had written more than 5 MB to your disk. "
        "What it wrote is still there."
    )
    assert seen[-1] == str(stopped.value)
    assert not (tmp_path / "copy14.bin").exists()


def test_redirected_output_counts_toward_the_write_limit(tmp_path: Path) -> None:
    line = "$s = 'x' * 100000; 1..100 | ForEach-Object { $s; Start-Sleep -Milliseconds 30 }"
    with pytest.raises(Precondition, match="had written more than"):
        runner(tmp_path, max_written=2_000_000).run(shell(line), approved=False)


def test_a_confirmed_command_gets_the_larger_write_limit(tmp_path: Path) -> None:
    tools = runner(tmp_path, max_written=5_000_000, approved_max_written=100_000_000)
    assert "done" in tools.run(shell(COPIES, "confirm", "R2"), approved=True)


def test_a_writing_command_is_stopped_when_the_disk_is_nearly_full(tmp_path: Path) -> None:
    tools = runner(tmp_path, low_disk_written=5_000_000, free_bytes=lambda _: 1_000_000_000)
    with pytest.raises(Precondition, match="less than 2 GB free"):
        tools.run(shell(COPIES, "confirm", "R2"), approved=True)


def test_a_nearly_full_disk_does_not_stop_a_command_that_writes_little(tmp_path: Path) -> None:
    """docker pull is this case: Docker's service, outside the job, writes the image."""
    tools = runner(tmp_path, free_bytes=lambda _: 0)
    assert "pulled" in tools.run(shell("Start-Sleep 1; 'pulled'"), approved=False)


def test_the_write_limits_are_5_gb_unasked_and_10_gb_confirmed(tmp_path: Path) -> None:
    tools = ToolRunner(tmp_path, lambda: None)
    assert (tools.max_written, tools.approved_max_written) == (5_000_000_000, 10_000_000_000)
    assert tools.min_free == 2_000_000_000
