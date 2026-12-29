"""The user's own folders where Windows really keeps them (OneDrive moves them), and what still asks."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import updraft_protocol as p
from updraft_host.tools import ToolRunner, folders
from updraft_protocol import rules

pytestmark = pytest.mark.safety


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home whose Desktop and Documents were moved, with the old empty Desktop left behind."""
    home = tmp_path / "home"
    moved = {
        name: home / name for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")
    }
    (home / "Desktop").mkdir(parents=True)
    moved["Desktop"] = home / "OneDrive" / "O'Desk top"
    moved["Documents"] = moved["Desktop"] / "Documents"
    for folder in moved.values():
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(folders, "real", lambda _home: moved)
    return home


def runner(home: Path) -> ToolRunner:
    return ToolRunner(home.parent / "work", lambda: None, home=home, timeout_s=30)


def command(kind: str, verdict: str = "allow", **args: str) -> p.Command:
    return p.Command(cid="c", kind=kind, args=args, verdict=verdict)  # type: ignore[arg-type]


def test_files_and_listings_use_the_folder_the_user_sees(home: Path) -> None:
    tools = runner(home)
    desk = home / "OneDrive" / "O'Desk top"
    note = command("write_file", path="~/Desktop/a.txt", content="x")
    assert tools.needs_review(note) == ""
    assert "~/Desktop/a.txt" in tools.run(note, approved=False)
    assert (desk / "a.txt").exists() and not (home / "Desktop" / "a.txt").exists()
    assert "a.txt" in tools.run(command("list_folder", path="~/Desktop", match=""), approved=False)
    assert "~/Documents/new" in tools.run(command("make_folder", path="~/Documents/new"), approved=False)
    assert (desk / "Documents" / "new").is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
def test_a_shell_line_renames_on_the_desktop_the_user_sees(home: Path) -> None:
    desk = home / "OneDrive" / "O'Desk top"
    (desk / "my demo").mkdir()
    line = "Rename-Item '~/Desktop/my demo' 'demo 2'"
    runner(home).run(command("shell", command=line), approved=False)
    assert (desk / "demo 2").is_dir()


def test_only_whole_paths_in_a_line_are_changed(home: Path) -> None:
    places = folders.real(home)
    for line in (
        "echo 'in ~/Desktop now'",
        "ls ~/Desktopper",
        "ls '$HOME/Desktop'",
        "ls x~/Desktop",
        "ls ~/a",
    ):
        assert folders.expand_line(line, places) == line
    assert folders.expand_line("ls ~/Desktop | sort", places).endswith("O''Desk top' | sort")


@pytest.mark.parametrize("place", [r"\\server\share\Documents", "OneDrive - Contoso/Documents", ".", "C:/"])
def test_inv7_a_shared_folder_asks(home: Path, monkeypatch: pytest.MonkeyPatch, place: str) -> None:
    moved = dict(folders.real(home), Documents=home / place)
    monkeypatch.setattr(folders, "real", lambda _home: moved)
    tools = runner(home)
    assert not folders.is_private(home / place, home)
    if not place.startswith("\\"):  # never look for a server from a test
        assert tools.needs_review(command("shell", command="Move-Item ~/Downloads/a.pdf ~/Documents"))
        assert tools.needs_review(command("make_folder", path="~/Documents/new"))


def test_a_stand_in_home_never_reaches_the_real_folders(tmp_path: Path) -> None:
    assert folders.real(tmp_path)["Desktop"] == tmp_path / "Desktop"


def shell(line: str) -> str:
    return rules.review(p.Command(cid="c", kind="shell", args={"command": line}), p.UiaSnapshot(
        window=p.WindowInfo(hwnd=0, title="", process=""), elements=[]), "").command.verdict  # fmt: skip


def test_quoted_names_with_spaces_are_everyday() -> None:
    assert shell("Move-Item '~/Downloads/my bill (1).pdf' ~/Documents") == "allow"
    assert shell('Rename-Item "~/Desktop/demo" "demo 2"') == "allow"


@pytest.mark.parametrize(
    "line",
    [
        "Move-Item '~/Downloads/a b.ps1' ~/Documents",
        "Move-Item '~/Downloads/a.pdf' '~/Documents/a.ps1'",
        "Move-Item '~/Downloads/*' ~/Documents",
        "Move-Item '~/Downloads/../x.pdf' ~/Documents",
        "Move-Item '~/Downloads' ~/Documents",
        "Move-Item '~/Downloads/a.pdf' 'WindowsPowerShell/a.pdf'",
        "Move-Item '~/Downloads/a.pdf' 'Startup /a.pdf'",
        'Move-Item "~/Downloads/$(calc).pdf" ~/Documents',
        "Move-Item 'a.pdf''; calc; ''b' ~/Documents",
        "Move-Item 'a.pdf' 'b.ps1 '",
        "New-Item '.git/hooks/x'",
        "Move-Item 'stuff' '~/Documents/WindowsPowerShell./Modules'",
        "Move-Item stuff ~/Documents/WindowsPowerShell./Modules",
        "Get-ChildItem ~/De\u017fktop",
    ],
)
def test_inv5_quotes_do_not_hide_what_asks(line: str) -> None:
    assert shell(line) == "confirm"


def test_the_date_is_not_outside_text() -> None:
    assert not rules.taints("shell", {"command": "Get-Date"})
    assert rules.taints("shell", {"command": "Get-Content a.txt"})


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell")
@pytest.mark.parametrize(
    "line",
    [
        'Write-Output "~/Desktop/it\u2019; Write-Output PWNED; #"',
        'Write-Output "~/Desktop/a`"; Write-Output PWNED; #"',
        "Write-Output '~/Desktop/it''; Write-Output PWNED; #'",
        'Write-Output \u2018 "~/Desktop/a ; Write-Output PWNED ; " \u2019',
        "# don't\nWrite-Output '\"~/Desktop/a ; Write-Output PWNED ; \"'",
        "Write-Output it`'s'\"~/Desktop/a ; Write-Output PWNED ; \"'",
        "Write-Output 'x''~/Desktop/a ; Write-Output PWNED ; '",
        "Write-Output ${'} ' \"~/Desktop/a ; Write-Output PWNED ; \" '",
        'Write-Output "$(\'"\')" \' "~/Desktop/a ; Write-Output PWNED ; " \'',
    ],
)
def test_inv5_quoted_text_stays_text(home: Path, line: str) -> None:
    if "$" in line:  # these print more than one piece, so it is enough that nothing was changed
        assert runner(home).located(line) == line
        return
    said = runner(home).run(command("shell", "confirm", command=line), approved=True)
    assert len(said.strip().splitlines()) == 1 and "PWNED" in said  # printed as text, on one line


def test_a_network_folder_is_never_looked_up(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    moved = dict(folders.real(home), Documents=Path("//server/share/Documents"))
    monkeypatch.setattr(folders, "real", lambda _home: moved)
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        assert not str(self).startswith("\\\\"), "looked up a network path"
        return real_resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    tools = runner(home)
    assert tools.needs_review(command("shell", command="Move-Item ~/Downloads/a.pdf ~/Documents"))
    assert tools.needs_review(command("make_folder", path="~/Documents/new"))


def test_a_line_left_as_it_is_says_which_folder_it_uses(home: Path) -> None:
    tools = runner(home)
    line = 'Get-Content "~/Desktop/Bob\u2019s notes.txt"'
    assert tools.located(line) == line and tools.left_behind(line) == ["Desktop"]
    assert tools.left_behind("Get-Content ~/Desktop/a.txt") == []
    assert tools.left_behind("ls ~/Downloads # here") == []
