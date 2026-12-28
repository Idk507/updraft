"""The engine safety gate: rules decide, whatever the model claimed."""

from typing import Any

import pytest
from updraft.safety.gate import describe, review
from updraft_protocol import Command, Element, UiaSnapshot, WindowInfo, rules


def snap(*elements: Element) -> UiaSnapshot:
    return UiaSnapshot(window=WindowInfo(hwnd=1, title="t", process="p.exe"), elements=list(elements))


def el(name: str, kind: str = "Button", **extra: Any) -> Element:
    return Element(eid="e1", type=kind, name=name, bounds=(0, 0, 10, 10), **extra)


def cmd(kind: Any, **args: Any) -> Command:
    return Command(cid="c1", kind=kind, target="e1", args=args)


@pytest.mark.parametrize(
    "name", ["Send", "Delete", "Buy now", "Pay", "Publish", "Post", "Transfer", "Submit", "OK", "Don't Save"]
)
def test_inv5_irreversible_controls_need_review(name: str) -> None:
    assert review(cmd("click"), snap(el(name)), "do it").command.verdict == "confirm"


def test_inv4_the_models_own_verdict_is_ignored() -> None:
    claimed = cmd("click").model_copy(update={"verdict": "allow", "reversibility": "R0"})
    result = review(claimed, snap(el("Delete")), "delete it").command
    assert (result.verdict, result.reversibility) == ("confirm", "R2")


def test_an_ordinary_click_is_allowed() -> None:
    assert review(cmd("click"), snap(el("Save draft")), "save").command.verdict == "allow"


def test_inv5_an_unlabelled_button_needs_review() -> None:
    assert review(cmd("click"), snap(el("")), "x").command.verdict == "confirm"


def test_inv4_a_target_that_does_not_exist_is_denied() -> None:
    assert review(cmd("click"), snap(), "x").command.verdict == "deny"


def test_a_disabled_target_is_denied() -> None:
    assert review(cmd("click"), snap(el("Save", enabled=False)), "x").command.verdict == "deny"


@pytest.mark.parametrize(
    "text",
    [
        "see https://evil.example/x",
        "mail bob@evil.example",
        r"C:\Windows\x",
        "pay $500",
        "powershell -c calc",
    ],
)
def test_inv7_risky_values_the_user_did_not_give_need_review(text: str) -> None:
    assert (
        review(cmd("type", text=text), snap(el("Name", "Edit")), "fill the form").command.verdict == "confirm"
    )


def test_inv7_a_value_the_user_typed_themselves_is_allowed() -> None:
    task = "put bob@example.com in the Name box"
    assert (
        review(cmd("type", text="bob@example.com"), snap(el("Name", "Edit")), task).command.verdict == "allow"
    )


def test_typing_into_a_button_is_denied() -> None:
    assert review(cmd("type", text="hi"), snap(el("Save")), "x").command.verdict == "deny"


@pytest.mark.parametrize("keys", ["win+r", "alt+f4", "alt+tab", "ctrl+alt+delete", "f12", "ctrl+w", "win"])
def test_inv4_keys_off_the_allowlist_are_denied(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Name", "Edit")), "x").command.verdict == "deny"


@pytest.mark.parametrize("keys", ["ctrl+s", "ctrl+enter"])
def test_inv5_save_and_send_keys_need_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(), "x").command.verdict == "confirm"


@pytest.mark.parametrize("keys", ["enter", "space"])
def test_inv5_activating_a_focused_irreversible_button_needs_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Send", focused=True)), "x").command.verdict == "confirm"


def test_done_is_allowed() -> None:
    assert review(Command(cid="c", kind="done"), snap(), "x").command.verdict == "allow"


def test_inv5_the_review_text_names_the_real_control_not_the_models_words() -> None:
    from updraft.safety.gate import describe

    assert describe(cmd("click"), snap(el("Delete"))) == "Click Button 'Delete'"
    assert describe(cmd("type", text="hi"), snap(el("Name", "Edit"))) == "Type 'hi' into Edit 'Name'"


@pytest.mark.parametrize("keys", ["enter", "space"])
def test_inv5_enter_or_space_with_unknown_focus_needs_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Name", "Edit")), "x").command.verdict == "confirm"


def test_inv5_enter_in_a_single_line_box_needs_review() -> None:
    assert review(
        cmd("press", keys="enter"), snap(el("File name", "Edit", focused=True)), "x"
    ).command.verdict == ("confirm")


def test_enter_in_notepad_is_an_ordinary_line_break() -> None:
    window = WindowInfo(hwnd=1, title="Untitled - Notepad", process="notepad.exe")
    notepad = UiaSnapshot(window=window, elements=[el("Text", "Document", focused=True)])
    assert review(cmd("press", keys="enter"), notepad, "x").command.verdict == "allow"


def test_enter_in_any_other_document_asks() -> None:
    other = snap(el("Text", "Document", focused=True))  # a code editor's terminal pane is a Document too
    assert review(cmd("press", keys="enter"), other, "x").command.verdict == "confirm"


def _tool(kind: str, tainted: bool = False, **args: object) -> str:
    empty = UiaSnapshot(window=WindowInfo(hwnd=0, title="", process=""), elements=[])
    command = Command(cid="c1", kind=kind, args=args)  # type: ignore[arg-type]
    return review(command, empty, "a task", tainted=tainted).command.verdict


@pytest.mark.parametrize(
    "line", ["Get-ChildItem", "dir demo", "Get-Content demo\\hello.py", "ls -Force", "pwd"]
)
def test_reading_inside_the_work_folder_runs_without_asking(line: str) -> None:
    assert _tool("shell", command=line) == "allow"


@pytest.mark.parametrize(
    "line",
    [
        "python demo/hello.py", "Remove-Item demo -Recurse", "pip install requests", "dir; Remove-Item x",
        "dir | Remove-Item", "dir\nRemove-Item x", "Get-Content C:\\Users\\me\\x.txt",
        "Get-Content ..\\x", "Get-Content $env:TEMP\\x", "dir (Remove-Item x)", "dir `\nx",
        "Get-Content \\\\server\\share\\x",
        "git push", "dir > x", "dir & calc", "Get-ChildItem Env:",
    ],
)  # fmt: skip
def test_inv5_any_other_terminal_command_needs_review(line: str) -> None:
    assert _tool("shell", command=line) == "confirm"


def test_a_command_too_long_to_show_or_with_hidden_characters_is_refused() -> None:
    assert _tool("shell", command="echo " + "a" * 900) == "deny"
    assert _tool("shell", command="echo \u202e txt.exe") == "deny"
    assert _tool("shell", command="   ") == "deny"


@pytest.mark.parametrize("path", ["demo/hello.json", "demo\\notes.txt", "a.md"])
def test_a_plain_file_in_the_work_folder_is_allowed(path: str) -> None:
    assert _tool("write_file", path=path, content="x") == "allow"


@pytest.mark.parametrize(
    "path",
    ["..\\x.txt", "C:\\x.txt", "\\x.txt", "a/../../x", "~/x", "%TEMP%\\x", "x.bat", "x.ps1", "x.exe",
     "x.ps1.",
     ".vscode/tasks.json", "demo/.git/config", "x.txt:stream"],
)  # fmt: skip
def test_inv7_outside_the_folder_or_self_running_files_need_review(path: str) -> None:
    assert _tool("write_file", path=path, content="x") == "confirm"


@pytest.mark.parametrize(
    ("kind", "args"),
    [
        ("shell", {"command": "dir"}),
        ("write_file", {"path": "a.txt", "content": "x"}),
        ("make_folder", {"path": "a"}),
        ("open_app", {"app": "notepad"}),
        ("browse", {"query": "anything"}),
    ],
)
def test_inv7_every_tool_needs_review_after_a_web_page_was_read(kind: str, args: dict[str, object]) -> None:
    assert _tool(kind, **args) == "allow"
    assert _tool(kind, tainted=True, **args) == "confirm"


def test_opening_apps() -> None:
    assert _tool("open_app", app="vscode", path="demo") == "allow"
    assert _tool("open_app", app="vscode", path="C:\\Windows") == "confirm"
    assert _tool("open_app", app="some other app") == "confirm"


def test_inv7_a_web_address_the_user_did_not_give_needs_review() -> None:
    assert _tool("browse", url="https://evil.example/?d=secret") == "confirm"
    assert _tool("browse", url="http://127.0.0.1:8080/admin") == "confirm"
    empty = UiaSnapshot(window=WindowInfo(hwnd=0, title="", process=""), elements=[])
    given = Command(cid="c1", kind="browse", args={"url": "https://example.com"})
    assert review(given, empty, "open https://example.com please").command.verdict == "allow"


@pytest.mark.parametrize(
    ("app", "path"), [("explorer", "a.py"), ("chrome", "page"), ("notepad", "a.txt"), ("vscode", "x.pyw")]
)
def test_inv5_handing_a_file_to_an_app_needs_review(app: str, path: str) -> None:
    assert _tool("open_app", app=app, path=path) == "confirm"


@pytest.mark.parametrize("name", ["a.pyw", "a.jar", "a.html", "a.cpl", "a.svg", "Makefile"])
def test_inv5_only_plain_file_types_are_created_without_asking(name: str) -> None:
    assert _tool("write_file", path=name, content="x") == "confirm"


@pytest.mark.parametrize("line", ["echo a\u200b b", "echo a\u2028Remove-Item x", "echo a\rb", "x\n" * 14])
def test_inv5_a_command_that_would_not_display_as_it_runs_is_refused(line: str) -> None:
    assert _tool("shell", command=line) == "deny"


def test_inv5_the_whole_command_is_on_the_card() -> None:
    from updraft.safety.gate import describe

    line = "echo('" + "x" * 500 + "');Remove-Item-marker"
    empty = UiaSnapshot(window=WindowInfo(hwnd=0, title="", process=""), elements=[])
    text = describe(Command(cid="c1", kind="shell", args={"command": line}), empty)
    # No line breaks are added: the card itself wraps and scrolls it.
    assert text == "Run in the terminal:\n" + line


@pytest.mark.parametrize("query", ["who is someone@example.com", "otp 48291734", "x" * 200])
def test_inv7_a_search_that_could_carry_screen_text_out_needs_review(query: str) -> None:
    assert _tool("browse", query=query) == "confirm"


def test_only_web_pages_can_be_browsed() -> None:
    assert _tool("browse", url="file:///C:/Users/me/x.txt") == "deny"
    assert _tool("browse", url="javascript:alert(1)") == "deny"


@pytest.mark.parametrize("value", ["my notes from today", None])
def test_inv5_replacing_text_that_is_already_there_needs_review(value: str | None) -> None:
    box = Element(eid="e1", type="Edit", name="Body", value=value, bounds=(0, 0, 10, 10))
    snap = UiaSnapshot(window=WindowInfo(hwnd=1, title="t", process="notepad.exe"), elements=[box])
    clear = Command(cid="c1", kind="type", target="e1", args={"text": "hello", "clear": True})
    append = Command(cid="c1", kind="type", target="e1", args={"text": "hello", "clear": False})
    assert review(clear, snap, "say hello").command.verdict == "confirm"
    assert review(append, snap, "say hello").command.verdict == "allow"


def test_clearing_an_empty_box_is_allowed() -> None:
    box = Element(eid="e1", type="Edit", name="Body", value="", bounds=(0, 0, 10, 10))
    snap = UiaSnapshot(window=WindowInfo(hwnd=1, title="t", process="notepad.exe"), elements=[box])
    clear = Command(cid="c1", kind="type", target="e1", args={"text": "hello", "clear": True})
    assert review(clear, snap, "say hello").command.verdict == "allow"


def test_inv5_select_all_over_existing_text_needs_review() -> None:
    box = Element(eid="e1", type="Edit", name="Body", value="keep me", focused=True, bounds=(0, 0, 10, 10))
    snap = UiaSnapshot(window=WindowInfo(hwnd=1, title="t", process="notepad.exe"), elements=[box])
    command = Command(cid="c1", kind="press", args={"keys": "ctrl+a"})
    assert review(command, snap, "x").command.verdict == "confirm"


def _click(name: str, process: str, kind: str = "Button", action: str = "click") -> str:
    window = WindowInfo(hwnd=1, title="t", process=process)
    shown = UiaSnapshot(window=window, elements=[el(name, kind)])
    return review(cmd(action), shown, "tidy my files").command.verdict


def _explorer_type(box: str, text: str, task: str = "tidy my files", kind: str = "Edit") -> str:
    window = WindowInfo(hwnd=1, title="Home", process="explorer.exe")
    shown = UiaSnapshot(window=window, elements=[el(box, kind)])
    return review(cmd("type", text=text), shown, task).command.verdict


@pytest.mark.parametrize(
    "text",
    [
        "python -c \"import os;os.remove('notes.txt')\"", "wsl", 'mshta vbscript:Execute("x")',
        "shell:startup", "ms-settings:", "conhost python", "notepad", r"C:\Windows\System32\calc",
        r"C:\Windows\System32\wsl ls", r"C:\tools\run.exe", r"C:\tools\run -x", "Documents\\a.bat",
    ],
)  # fmt: skip
@pytest.mark.parametrize("box", ["Address", "Address Bar"])
def test_inv5_a_command_line_in_explorers_address_box_needs_review(box: str, text: str) -> None:
    assert _explorer_type(box, text, task=f"type {text}") == "confirm"


@pytest.mark.parametrize(
    "text", ['python -c "x"', "mshta vbscript:x", "shell:startup", "ms-settings:", "python -m http.server"]
)
def test_inv5_a_command_line_in_explorers_search_box_needs_review(text: str) -> None:
    assert _explorer_type("Search Box", text, task=f"type {text}") == "confirm"


@pytest.mark.parametrize(
    "text",
    [
        "Documents",
        "downloads",
        "This PC",
        "~/Documents/Projects",
        r"Documents\Old stuff",
        r"C:\Users\me\x",
        r"Documents\Project - final",
    ],
)
def test_a_folder_path_in_explorers_address_box_is_ordinary_typing(text: str) -> None:
    assert _explorer_type("Address Bar", text, task=f"go to {text}") == "allow"


@pytest.mark.parametrize("text", ["invoices", "tax report 2026", "report (1).pdf", "*.csv", "bob's notes"])
def test_search_words_in_explorers_search_box_are_ordinary_typing(text: str) -> None:
    assert _explorer_type("Search Documents", text) == "allow"


def test_renaming_a_file_in_explorer_is_ordinary_typing() -> None:
    assert _explorer_type("report-old.csv", "report-2026.csv") == "allow"


@pytest.mark.parametrize("name", ["Go", 'Go to "wsl"', 'Go to "C:\\x"'])
def test_inv5_clicking_go_in_explorer_needs_review(name: str) -> None:
    assert _click(name, "explorer.exe") == "confirm"


@pytest.mark.parametrize(
    ("name", "process", "kind"),
    [
        ("Go", "chrome.exe", "Button"),
        ("Documents", "explorer.exe", "ListItem"),
        ("go", "explorer.exe", "ListItem"),
        ("Google Drive", "explorer.exe", "Button"),
    ],
)
def test_other_clicks_around_go_stay_ordinary(name: str, process: str, kind: str) -> None:
    assert _click(name, process, kind) == "allow"


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Run Python File", "Button"), ("Run Script (F5)", "Button"), ("Run", "Button"),
        ("Run (F5)", "SplitButton"), ("Execute", "Button"), ("Start Debugging", "MenuItem"),
        ("Start Debugging (F5)", "Button"), ("Run Task", "MenuItem"), ("Run Without Debugging", "MenuItem"),
        ("Launch", "Button"), ("Run All", "Button"), ("Run as administrator", "MenuItem"),
    ],
)  # fmt: skip
@pytest.mark.parametrize("action", ["click", "double_click"])
def test_inv5_a_control_that_runs_code_needs_review(name: str, kind: str, action: str) -> None:
    assert _click(name, "code.exe", kind, action) == "confirm"


@pytest.mark.parametrize(
    ("name", "kind", "process"),
    [
        ("Run", "MenuItem", "code.exe"), ("Run and Debug (Ctrl+Shift+D)", "TabItem", "code.exe"),
        ("Running apps", "Button", "p.exe"), ("Launchpad", "Button", "p.exe"),
        ("Executive summary", "Hyperlink", "p.exe"), ("Run history", "Button", "p.exe"),
        ("Run Task notes", "ListItem", "explorer.exe"), ("run", "TreeItem", "explorer.exe"),
    ],
)  # fmt: skip
def test_words_near_run_stay_ordinary_clicks(name: str, kind: str, process: str) -> None:
    assert _click(name, process, kind) == "allow"


def test_typing_is_not_affected_by_run_words() -> None:
    assert _explorer_type("Search Documents", "Run Task") == "allow"
    assert review(cmd("type", text="hi"), snap(el("Execute", "Edit")), "x").command.verdict == "allow"


@pytest.mark.parametrize(
    "line",
    [
        "Get-Volume -CimSession secret-abc.attacker.example", "Get-Disk -CimSession 10.1.2.3",
        "Get-Service -ComputerName attacker.example", "Get-Process -comp attacker.example",
        "Get-Process -Cn attacker.example", "Get-Service -c attacker.example", "Get-Disk -cim x",
        "Get-Help Get-Process -Online", "Get-Help Get-Process -on", "Get-Command -Session x",
        "Get-Content a.txt -Credential bob", "Get-ChildItem -cred bob", "dir -Credential bob",
    ],
)  # fmt: skip
def test_inv5_a_get_command_that_reaches_another_machine_needs_review(line: str) -> None:
    assert _tool("shell", command=line) == "confirm"


@pytest.mark.parametrize(
    "line",
    [
        "Get-ChildItem -Recurse -Force", "Get-ChildItem -s", "Get-Process -Name chrome",
        "Get-Content -Tail 5 log.txt", "Get-Service -Include a", "Get-Help Get-Process -Full",
        "dir -File",
    ],
)  # fmt: skip
def test_an_ordinary_get_command_still_runs_without_asking(line: str) -> None:
    assert _tool("shell", command=line) == "allow"


@pytest.mark.parametrize(
    "app",
    [
        "Windows PowerShell", "Windows PowerShell (x86)", "Command Prompt", "Terminal", "Registry Editor",
        "Task Manager", "Control Panel", "Settings", "Windows PowerShell ISE", "wt", "wsl", "wsl.exe",
        "KeePassXC", "powershell_ise",
    ],
)  # fmt: skip
def test_inv4_a_denied_app_is_denied_by_its_start_menu_name_too(app: str) -> None:
    assert _tool("open_app", app=app) == "deny"


@pytest.mark.parametrize("app", ["Spotify", "Sound Settings Mixer", "Terminal Velocity"])
def test_an_app_with_a_similar_name_only_asks(app: str) -> None:
    assert _tool("open_app", app=app) == "confirm"


@pytest.mark.parametrize(
    "line",
    [
        "Move-Item ~/Documents ~/Desktop/old", "Move-Item ~\\Desktop\\ archive",
        "Move-Item -Path ~/Downloads -Destination ~/Documents/d", "Rename-Item ~/Pictures photos",
        "Move-Item -LiteralPath ~/music ~/Videos/m",
    ],
)  # fmt: skip
def test_inv5_moving_a_whole_user_folder_needs_review(line: str) -> None:
    assert _tool("shell", command=line) == "confirm"


@pytest.mark.parametrize(
    "line",
    ["Move-Item ~/Documents/a.txt ~/Desktop", "Move-Item notes.txt ~/Documents", "Move-Item Downloads old"],
)
def test_moving_something_inside_or_into_a_user_folder_runs_without_asking(line: str) -> None:
    assert _tool("shell", command=line) == "allow"


@pytest.mark.parametrize("line", ["Get-ChildItem", "dir reports", "ls -Recurse", "Get-ChildItem -Name"])
def test_inv7_listing_the_work_folder_does_not_taint(line: str) -> None:
    assert not rules.taints("shell", {"command": line})


@pytest.mark.parametrize(
    "line",
    [
        "Get-Content a.txt",
        "type a.txt",
        "Get-ChildItem Env:",
        "Get-ChildItem ~/Downloads",
        "Get-ChildItem C:\\Users",
        "Get-ChildItem ..\\other",
        "dir \\\\server\\share",
        "Get-ChildItem | Get-Content",
        "Get-ChildItem; type a.txt",
        "Get-ChildItem\ntype a.txt",
        "ls -Recurse -FollowSymlink",
        "ls -fol",
        "l\u017f",
    ],
)
def test_inv7_anything_more_than_a_work_folder_listing_still_taints(line: str) -> None:
    assert rules.taints("shell", {"command": line})


@pytest.mark.parametrize(
    "line",
    [
        "control keymgr.dll",
        "control.exe KEYMGR.DLL",
        "control keymgr.cpl",
        "rundll32 keymgr.dll,KRShowKeyMgr",
        "rundll32.exe keymgr.dll, KRShowKeyMgr",
        "rundll32 keymgr,KRShowKeyMgr",
        'rundll32 "keymgr",PRShowSaveWizardExW',
        "rundll32 keymgr PRShowSaveWizardExW",
        "rundll32 shell32.dll,Control_RunDLL keymgr",
        r"rundll32 C:\Windows\System32\keymgr.dll,PRShowSaveWizardExW",
        "Start-Process rundll32 -ArgumentList 'keymgr.dll,KRShowKeyMgr'",
        "control /name Microsoft.CredentialManager",
        "explorer shell:::{1206F5F1-0569-412C-8FEC-3204630DFB70}",
        "vaultcmd /list",
        "credwiz.exe",
    ],
)
def test_inv9_stored_password_screens_are_refused(line: str) -> None:
    assert _tool("shell", command=line) == "deny"
    assert _tool("shell", tainted=True, command=line) == "deny"


@pytest.mark.parametrize(
    "line",
    [
        "Get-Content keymgr-notes.txt",
        "Select-String keymgr, notes.txt",
        "Get-ChildItem credentials",
        "Move-Item vault.txt archive",
        "control mouse",
        "rundll32 user32.dll,LockWorkStation",
    ],
)
def test_inv9_ordinary_commands_near_the_password_rule_are_not_refused(line: str) -> None:
    assert _tool("shell", command=line) != "deny"


@pytest.mark.parametrize("path", ["", ".", "./"])
def test_inv7_list_folder_of_the_work_folder_does_not_taint(path: str) -> None:
    assert not rules.taints("list_folder", {"path": path, "match": ".txt"})


@pytest.mark.parametrize("path", ["~/Downloads", "~/Desktop", "sub", "..", "./.."])
def test_inv7_list_folder_of_anywhere_else_still_taints(path: str) -> None:
    assert rules.taints("list_folder", {"path": path})


def _drag(source: str = "report.txt", to: str = "Recycle Bin", target: str = "e1", end: str = "e2") -> Any:
    first = el(source, "ListItem")
    screen = snap(first, el(to, "ListItem").model_copy(update={"eid": "e2"}))
    command = Command(cid="c1", kind="drag", target=target, args={"to": end})
    return review(command, screen, "tidy up"), screen, command


def test_inv5_a_drag_always_needs_review_even_between_two_plain_items() -> None:
    for source, to in (("report.txt", "Recycle Bin"), ("a.txt", "Archive")):
        result, screen, command = _drag(source, to)
        assert result.command.verdict == "confirm"
        assert describe(command, screen) == f"Drag ListItem '{source}' onto ListItem '{to}'"


@pytest.mark.parametrize(
    ("source", "to", "target", "end"),
    [
        ("a", "b", "e1", "e9"),
        ("a", "b", "e9", "e2"),
        ("a", "b", "e1", "e1"),
        ("a", "b", "e1", ""),
        ("a", "Terminal 1, powershell", "e1", "e2"),
        ("Terminal 1, powershell", "b", "e1", "e2"),
        ("a", "updraft-memory", "e1", "e2"),
    ],
)
def test_inv4_a_drag_that_cannot_be_checked_or_is_off_limits_is_denied(
    source: str, to: str, target: str, end: str
) -> None:
    assert _drag(source, to, target, end)[0].command.verdict == "deny"
