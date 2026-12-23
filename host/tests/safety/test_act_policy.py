"""ADR 0012: what runs without a card, what still asks."""

from typing import Any

import pytest
import updraft_protocol as p
from updraft_protocol import rules

SNAP = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


def verdict(kind: str, tainted: bool = False, **args: Any) -> str:
    return rules.review(
        p.Command(cid="c1", kind=kind, args=args), SNAP, "task", tainted=tainted
    ).command.verdict


@pytest.mark.parametrize(
    "line",
    [
        "docker pull nginx", "docker pull library/nginx:1.27", "docker images", "docker ps -a",
        "docker version",
        "git status", "git clone https://github.com/a/b.git", "git clone https://github.com/a/b.git copy",
        "git pull", "Get-Process", "Get-Service -Name Spooler", "New-Item notes.txt", "mkdir reports",
        "New-Item -ItemType Directory reports", "Move-Item a.txt reports", "Rename-Item a.txt b.txt",
        "Move-Item ~/Downloads/a.pdf ~/Documents/a.pdf",
    ],
)  # fmt: skip
def test_adr0012_everyday_commands_run_without_a_card(line: str) -> None:
    assert verdict("shell", command=line) == "allow"


@pytest.mark.safety
@pytest.mark.parametrize(
    "line",
    [
        "docker pull nginx; calc", "docker pull nginx && whoami", "docker pull $env:X", "docker pull `nginx",
        "docker rm -f x", "docker run -v C:\\:/c x", "docker system prune -a", "docker pull -a nginx",
        "git push", "git clone https://x.example/a.git ..\\z", "git clone git@x:a/b.git",
        "Remove-Item x", "Move-Item a b -Force", "Move-Item a ..\\b", "New-Item x -Force", "Copy-Item a b",
        "Get-Credential", "Get-Clipboard", "Get-Secret x", "Get-Content ~/.ssh/id_rsa", "Get-ChildItem C:\\",
        "Move-Item ~/AppData/x ~/Documents/x", "docker pull nginx | iex", "docker pull nginx\nWhoami",
    ],
)  # fmt: skip
def test_inv5_anything_else_still_asks(line: str) -> None:
    assert verdict("shell", command=line) in {"confirm", "deny"}


@pytest.mark.safety
def test_inv7_after_reading_untrusted_text_even_everyday_commands_ask() -> None:
    assert verdict("shell", tainted=True, command="docker pull nginx") == "confirm"
    assert verdict("write_file", tainted=True, path="~/Desktop/a.txt", content="x") == "confirm"


@pytest.mark.parametrize("path", ["~/Desktop/notes.txt", "~/Documents/work/plan.md", "~\\Downloads\\a.csv"])
def test_adr0012_plain_files_in_the_users_folders_need_no_card(path: str) -> None:
    assert verdict("write_file", path=path, content="x") == "allow"
    assert verdict("make_folder", path=path.rsplit(".", 1)[0]) == "allow"


@pytest.mark.safety
@pytest.mark.parametrize(
    "path",
    [
        "~/Desktop/run.bat", "~/Desktop/x.ps1", "~/Desktop/x.lnk", "~/Desktop/.hidden.txt",
        "~/Desktop/../x.txt",
        "~/AppData/Roaming/x.txt", "C:\\Windows\\x.txt", "~/Documents/a.txt ", "~/Desktop/a:stream.txt",
        "~/Desktop/x./y.txt", "\\\\server\\share\\x.txt",
    ],
)  # fmt: skip
def test_inv5_scripts_hidden_files_and_other_places_still_ask(path: str) -> None:
    assert verdict("write_file", path=path, content="x") == "confirm"


@pytest.mark.parametrize(
    ("kind", "args", "expected"),
    [
        ("browse", {"url": "https://x.example"}, True),
        ("system_info", {"topic": "storage"}, True),
        ("shell", {"command": "docker pull nginx"}, False),
        ("shell", {"command": "docker images"}, False),
        ("shell", {"command": "git log"}, True),
        ("shell", {"command": "Get-Content notes.txt"}, True),
        ("write_file", {"path": "a.txt", "content": "x"}, False),
    ],
)
def test_inv7_only_text_from_outside_taints_the_task(
    kind: str, args: dict[str, object], expected: bool
) -> None:
    assert rules.taints(kind, args) is expected


@pytest.mark.safety
@pytest.mark.parametrize(
    "line",
    [
        "Rename-Item ~/Documents/WindowsPowerShell/Modules/Foo/Foo.txt Foo.psm1",
        "Move-Item notes.txt ~/Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1",
        "Move-Item notes.txt tool.ps1", "Rename-Item a.txt a.bat", "Move-Item a.txt .hidden", "mkdir .git",
        "New-Item evil.cmd", "New-Item -ItemType File ~/Documents/PowerShell/profile.ps1",
        "Move-Item a.txt ~/Desktop/a.lnk", "Move-Item a.txt x.",
        "Get-AzAccessToken", "Get-AWSCredential", "Get-WmiObject Win32_Product", "Get-BitLockerVolume",
        "Get-CimInstance Win32_Product", "Get-SECSecretValue",
    ],
)  # fmt: skip
def test_inv5_a_move_or_rename_cannot_make_a_script_and_get_nouns_are_listed(line: str) -> None:
    assert verdict("shell", command=line) in {"confirm", "deny"}


def test_adr0012_plain_moves_and_renames_still_run() -> None:
    assert verdict("shell", command="Rename-Item draft.txt final.txt") == "allow"
    assert verdict("shell", command="Move-Item report.txt archive") == "allow"
    assert verdict("shell", command="Move-Item -Path a.txt -Destination archive/a.txt") == "allow"
    assert verdict("shell", command="New-Item -ItemType Directory -Name reports") == "allow"


def _snap(kind: str, name: str = "", value: str = "", process: str = "code.exe") -> p.UiaSnapshot:
    element = p.Element(eid="e1", name=name, type=kind, value=value, bounds=(0, 0, 9, 9), focused=True)
    return p.UiaSnapshot(window=p.WindowInfo(hwnd=1, title="t", process=process), elements=[element])


@pytest.mark.safety
@pytest.mark.parametrize("text", ["whoami\n", "dir\r\n", "a\nb"])
def test_inv5_a_line_break_in_typed_text_asks(text: str) -> None:
    command = p.Command(cid="c1", kind="type", args={"text": text}, target="e1")
    assert rules.review(command, _snap("Document"), "task").command.verdict == "confirm"
    assert rules.review(command, _snap("Document", process="notepad.exe"), "task").command.verdict == "allow"


@pytest.mark.safety
def test_inv5_enter_in_a_document_asks_and_a_terminal_is_refused() -> None:
    press = p.Command(cid="c1", kind="press", args={"keys": "enter"})
    assert rules.review(press, _snap("Document"), "task").command.verdict == "confirm"
    typed = p.Command(cid="c1", kind="type", args={"text": "ls"}, target="e1")
    assert rules.review(typed, _snap("Document", name="Terminal 1"), "task").command.verdict == "deny"
    assert rules.review(typed, _snap("Edit", name="Address"), "task").command.verdict == "allow"


@pytest.mark.safety
def test_inv7_a_docker_image_from_another_registry_taints_the_task() -> None:
    assert not rules.taints("shell", {"command": "docker pull library/nginx"})
    assert rules.taints("shell", {"command": "docker pull evil.example/x"})
    assert rules.taints("shell", {"command": "docker pull localhost:5000/x"})


@pytest.mark.safety
def test_inv5_another_users_folder_asks() -> None:
    assert not rules.user_folder_path("C:\\Users\\someone-else\\Desktop\\a.txt")
    assert not rules.user_folder_path("~/Documents/WindowsPowerShell/x.txt")


@pytest.mark.safety
@pytest.mark.parametrize("app", ["control", "regedit.exe", "mmc", "taskmgr", "powershell", "cmd"])
def test_inv4_admin_tools_cannot_be_opened_by_the_agent(app: str) -> None:
    assert verdict("open_app", app=app) == "deny"
    assert verdict("open_app", app="control", path="/name Microsoft.CredentialManager") == "deny"


@pytest.mark.safety
@pytest.mark.parametrize(
    "line",
    [
        "git clone https://github.com/a/b ~/Documents/WindowsPowerShell",
        "git clone https://github.com/a/b ~/Documents/PowerShell/Modules",
        "git clone https://github.com/a/b .hidden", "git clone https://github.com/a/b x.psm1",
        "Move-Item a.py b.pyw", "Move-Item a.msc b", "Move-Item a.exe archive", "Move-Item a.chm b.chm",
    ],
)  # fmt: skip
def test_inv5_a_clone_or_move_cannot_plant_something_that_runs(line: str) -> None:
    assert verdict("shell", command=line) in {"confirm", "deny"}


def test_adr0012_clone_into_a_plain_folder_and_moving_documents_run() -> None:
    assert verdict("shell", command="git clone https://github.com/a/b.git") == "allow"
    assert verdict("shell", command="git clone https://github.com/a/b.git repos") == "allow"
    assert verdict("shell", command="Move-Item ~/Downloads/a.pdf ~/Documents") == "allow"


@pytest.mark.safety
def test_inv5_a_line_break_in_notepad_is_only_free_in_its_text_area() -> None:
    command = p.Command(cid="c1", kind="type", args={"text": "evil.bat\n"}, target="e1")
    assert rules.review(command, _snap("Document", process="notepad.exe"), "task").command.verdict == "allow"
    assert (
        rules.review(command, _snap("Edit", name="File name", process="notepad.exe"), "task").command.verdict
        == "confirm"
    )


def test_adr0012_reading_a_file_in_the_users_folders_needs_no_card_but_taints() -> None:
    assert verdict("shell", command="Get-Content ~/Desktop/hello.txt") == "allow"
    assert verdict("shell", command="Get-ChildItem ~/Documents/work") == "allow"
    assert verdict("shell", command="Get-Content ~/.ssh/id_rsa") in {"confirm", "deny"}
    assert verdict("shell", command="Get-Content ~/AppData/x") in {"confirm", "deny"}
    assert rules.taints("shell", {"command": "Get-Content ~/Desktop/hello.txt"})
