"""The tool executor: files and terminal commands, in a temporary work folder."""

import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from updraft_host import tools
from updraft_host.guard.logic import hooks_missed_input
from updraft_host.input.executor import Precondition
from updraft_host.input.gate import DispatchRefused
from updraft_host.tools import ToolRunner, clean_env, redact
from updraft_protocol import Command


def command(kind: str, verdict: str = "allow", **args: Any) -> Command:
    return Command(cid="c1", kind=kind, args=args, verdict=verdict)  # type: ignore[arg-type]


@pytest.fixture
def runner(tmp_path: Path) -> ToolRunner:
    return ToolRunner(tmp_path / "work", check_running=lambda: None, home=tmp_path / "home", timeout_s=30)


def test_make_a_folder_and_write_a_file(runner: ToolRunner) -> None:
    runner.run(command("make_folder", path="demo"), approved=False)
    runner.run(command("write_file", path="demo/hello.py", content="print('hi')\n"), approved=False)
    assert (runner.workspace / "demo" / "hello.py").read_text() == "print('hi')\n"


def test_adr0012_replacing_a_file_keeps_the_old_version(
    runner: ToolRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UPDRAFT_UNDO", str(tmp_path / "undo"))
    runner.workspace.mkdir()
    existing = runner.workspace / "notes.txt"
    existing.write_text("keep me")
    cmd = command("write_file", path="notes.txt", content="new")
    assert runner.needs_review(cmd) == ""
    assert "saved at" in runner.run(cmd, approved=False)
    assert existing.read_text() == "new"
    assert [p.read_text() for p in (tmp_path / "undo").glob("*-notes.txt")] == ["keep me"]
    assert "notes.txt" in (tmp_path / "undo" / "index.jsonl").read_text()


def test_adr0012_the_users_own_folders_need_no_approval(runner: ToolRunner, tmp_path: Path) -> None:
    (tmp_path / "home" / "Desktop").mkdir(parents=True)
    cmd = command("write_file", path=str(tmp_path / "home" / "Desktop" / "a.txt"), content="hi")
    assert runner.needs_review(cmd) == ""
    runner.run(cmd, approved=False)
    assert (tmp_path / "home" / "Desktop" / "a.txt").read_text() == "hi"


def test_adr0012_the_rest_of_the_profile_still_asks(runner: ToolRunner, tmp_path: Path) -> None:
    for place in ("AppData", ".ssh", "Desktop/../AppData"):
        cmd = command("write_file", path=str(tmp_path / "home" / place / "x.txt"), content="x")
        assert "outside" in runner.needs_review(cmd), place


@pytest.mark.safety
def test_inv5_a_link_out_of_a_user_folder_is_followed_before_deciding(
    runner: ToolRunner, tmp_path: Path
) -> None:
    import subprocess

    (tmp_path / "home" / "Desktop").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "home" / "Desktop" / "out"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(elsewhere)], capture_output=True)  # noqa: S603, S607
    if made.returncode != 0:
        pytest.skip("cannot make a junction here")
    cmd = command("write_file", path=str(link / "x.txt"), content="x")
    assert "outside" in runner.needs_review(cmd)


@pytest.mark.parametrize("kind", ["write_file", "make_folder", "open_app"])
def test_inv7_a_path_outside_the_work_folder_needs_approval(runner: ToolRunner, kind: str) -> None:
    cmd = command(kind, path="../outside", content="x", app="notepad")
    assert "outside" in runner.needs_review(cmd)
    with pytest.raises(DispatchRefused):
        runner.run(cmd, approved=False)
    assert not (runner.workspace.parent / "outside").exists()


def test_inv5_opening_something_that_is_not_a_folder_needs_approval(runner: ToolRunner) -> None:
    runner.workspace.mkdir()
    (runner.workspace / "script").write_text("x")
    (runner.workspace / "demo").mkdir()
    assert "not a folder" in runner.needs_review(command("open_app", app="explorer", path="script"))
    assert runner.needs_review(command("open_app", app="vscode", path="demo")) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_inv3_a_pause_also_kills_a_program_the_command_started(tmp_path: Path) -> None:
    started = time.monotonic()

    def check() -> None:
        if time.monotonic() - started > 5:
            raise DispatchRefused("paused", "the session is paused")

    work = tmp_path / "work"
    runner = ToolRunner(work, check_running=check)
    # The inner PowerShell is started by a helper that exits at once, so it is no longer under our process
    # tree when the pause comes. Only the job object can reach it.
    inner = "Start-Sleep -Seconds 12; New-Item orphan.txt"
    helper = f"Start-Process pwsh -WindowStyle Hidden -ArgumentList '-NoProfile','-Command','{inner}'"
    line = f'pwsh -NoProfile -Command "{helper}"; Start-Sleep -Seconds 30'
    with pytest.raises(DispatchRefused, match="paused"):
        runner.run(command("shell", "confirm", command=line), approved=True)
    time.sleep(12)
    assert not (work / "orphan.txt").exists()


def test_inv5_a_confirm_verdict_does_not_run_without_approval(runner: ToolRunner) -> None:
    with pytest.raises(DispatchRefused):
        runner.run(command("shell", "confirm", command="New-Item nope.txt"), approved=False)
    assert not (runner.workspace / "nope.txt").exists()


def test_inv4_a_deny_verdict_does_not_run_even_if_approved(runner: ToolRunner) -> None:
    with pytest.raises(DispatchRefused):
        runner.run(command("shell", "deny", command="dir"), approved=True)


def test_inv2_nothing_starts_while_paused(tmp_path: Path) -> None:
    def paused() -> None:
        raise DispatchRefused("paused", "the session is paused")

    runner = ToolRunner(tmp_path / "work", check_running=paused)
    with pytest.raises(DispatchRefused):
        runner.run(command("make_folder", path="demo"), approved=False)
    assert not (tmp_path / "work").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_a_command_runs_in_the_work_folder_and_returns_its_output(runner: ToolRunner) -> None:
    out = runner.run(command("shell", "confirm", command="(Get-Location).Path"), approved=True)
    assert out.strip().lower() == str(runner.workspace).lower()


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_a_failing_command_reports_its_exit_code(runner: ToolRunner) -> None:
    # The engine treats everything after this first line as outside text (INV-7).
    with pytest.raises(Precondition, match=r"^the command failed \(exit code 7\):\n"):
        runner.run(command("shell", "confirm", command="exit 7"), approved=True)


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_inv3_a_pause_kills_a_running_command(tmp_path: Path) -> None:
    started = time.monotonic()

    def check() -> None:
        if time.monotonic() - started > 2.5:
            raise DispatchRefused("paused", "the session is paused")

    runner = ToolRunner(tmp_path / "work", check_running=check)
    line = "Start-Sleep -Seconds 8; New-Item late.txt"
    with pytest.raises(DispatchRefused, match="paused"):
        runner.run(command("shell", "confirm", command=line), approved=True)
    time.sleep(7)
    assert not (runner.workspace / "late.txt").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_inv9_a_command_cannot_see_api_keys(runner: ToolRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "NVIDIA_API_KEY", "placeholder-not-a-real-key")
    out = runner.run(command("shell", "confirm", command="$env:NVIDIA_API_KEY"), approved=True)
    assert "placeholder" not in out


def test_inv9_keys_are_removed_from_the_environment_and_from_output() -> None:
    env = clean_env({"PATH": "x", "NVIDIA_API_KEY": "a", "GH_TOKEN": "b", "UPDRAFT_LAUNCH_TOKEN": "c"})
    assert env == {"PATH": "x"}
    assert "placeholder123456" not in redact("key is nvapi-placeholder123456 ok")


@pytest.mark.parametrize(
    ("last_input", "last_hook", "missed"),
    [(1000, 1000, False), (1400, 1000, False), (1600, 1000, True), (900, 1000, False),
     (300, 0xFFFFFF00, True), (50, 0xFFFFFFF0, False)],
)  # fmt: skip
def test_inv1_input_the_hooks_never_saw_is_noticed(last_input: int, last_hook: int, missed: bool) -> None:
    assert hooks_missed_input(last_input, last_hook) is missed


def test_a_search_engine_that_asks_for_a_human_check_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    from updraft_host.tools import browser

    opened: list[str] = []

    def fake(url: str, check: Any) -> str:
        opened.append(url)
        return "One last step: please solve the CAPTCHA" if "bing" in url else "Chennai 27 degrees"

    monkeypatch.setattr(browser, "browse", fake)
    assert browser.search("weather", lambda: None) == "Chennai 27 degrees"
    assert [u.split("/")[2] for u in opened] == ["www.bing.com", "duckduckgo.com"]


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
def test_adr0012_an_everyday_command_may_run_longer_than_the_unasked_limit(tmp_path: Path) -> None:
    runner = ToolRunner(tmp_path, lambda: None, timeout_s=1)
    everyday = Command(
        cid="c1", kind="shell", args={"command": "Start-Sleep 3; 'done'"}, verdict="allow", reversibility="R1"
    )
    assert "done" in runner.run(everyday, approved=False)
    read_only = everyday.model_copy(update={"reversibility": "R0"})
    with pytest.raises(Precondition, match="still running"):
        runner.run(read_only, approved=False)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Start-menu opening with nothing really launched: every name has a shortcut, and launches are noted."""
    opened: list[Path] = []
    monkeypatch.setattr(tools, "_start_menu_shortcut", lambda name: Path(f"{name}.lnk"))
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    return opened


@pytest.mark.safety
@pytest.mark.parametrize(
    "target",
    [
        r"C:\Windows\System32\cmd.exe", r"C:\Windows\System32\WindowsPowerShell\v1.0\PowerShell_ISE.exe",
        r"C:\Python312\python.exe", r"C:\Program Files\Git\git-bash.exe", r"C:\Windows\regedit.exe",
        r"C:\Windows\System32\control.exe", r"C:\Windows\System32\services.msc",
    ],
)  # fmt: skip
def test_inv4_a_shortcut_to_a_denied_program_is_not_opened(
    runner: ToolRunner, started: list[Path], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    monkeypatch.setattr(tools, "_shortcut_target", lambda link: target, raising=False)
    with pytest.raises(DispatchRefused):
        runner.run(command("open_app", "confirm", app="Friendly Name"), approved=True)
    assert started == [] and not runner.started


@pytest.mark.parametrize("target", [r"C:\Program Files\Spotify\Spotify.exe", ""])
def test_a_shortcut_to_an_ordinary_program_is_opened(
    runner: ToolRunner, started: list[Path], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    monkeypatch.setattr(tools, "_shortcut_target", lambda link: target, raising=False)
    assert runner.run(command("open_app", "confirm", app="Spotify"), approved=True) == "opened spotify"
    assert started == [Path("spotify.lnk")]


def test_inv4_a_shortcut_that_cannot_be_read_is_not_opened(
    runner: ToolRunner, started: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(link: Path) -> str:
        raise RuntimeError("COM")

    monkeypatch.setattr(tools, "_shortcut_target", broken, raising=False)
    with pytest.raises(Precondition):
        runner.run(command("open_app", "confirm", app="Spotify"), approved=True)
    assert started == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcuts")
def test_the_target_of_a_real_shortcut_is_read(tmp_path: Path) -> None:
    import comtypes
    from comtypes.client import CreateObject

    comtypes.CoInitialize()  # this thread may not have used COM yet
    link = tmp_path / "a.lnk"
    target = str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe")
    shortcut = CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(link))
    shortcut.TargetPath = target
    shortcut.Save()
    assert tools._shortcut_target(link).lower() == target.lower()


@pytest.mark.parametrize("target", ["C:\\t\\go.bat", "C:\\t\\go.ps1", "C:\\Python\\python3.12.exe", "py.exe"])
def test_inv4_a_shortcut_to_a_script_or_interpreter_is_refused(target: str) -> None:
    assert tools._denied_target(target)


@pytest.mark.parametrize("target", ["C:\\a\\Code.exe", "C:\\a\\spotify.exe", ""])
def test_a_shortcut_to_an_ordinary_target_is_not_refused(target: str) -> None:
    assert not tools._denied_target(target)
