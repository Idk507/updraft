"""ADR 0016: the user's own Chrome, other windows and email drafts, and what still asks."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host import __main__ as main
from updraft_host.input.allowlist import TargetWindow
from updraft_host.tools import ToolRunner, browser
from updraft_host.uia import windows
from updraft_protocol import rules

pytestmark = pytest.mark.safety

SNAP = p.UiaSnapshot(
    window=p.WindowInfo(hwnd=1, title="Inbox", process="chrome.exe"),
    elements=[
        p.Element(eid="e1", type="Button", name="Send", bounds=(0, 0, 9, 9)),
        p.Element(eid="e2", type="Edit", name="Search", value="", bounds=(0, 0, 9, 9), focused=True),
    ],
    windows=[p.OpenWindow(wid="w1", hwnd=7, process="notepad.exe")],
)


def verdict(kind: Any, task: str = "", target: str | None = None, tainted: bool = False, **args: Any) -> str:
    command = p.Command(cid="c1", kind=kind, args=args, target=target)
    return rules.review(command, SNAP, task, tainted=tainted).command.verdict


@pytest.mark.parametrize(
    ("url", "task"),
    [
        ("https://mail.google.com/", "open gmail and read the first mail"),
        ("https://www.youtube.com", "Open YouTube"),
        ("https://github.com", "go to github.com"),
        ("https://a.example/x?y=1", "open https://a.example/x?y=1"),
    ],
)
def test_adr0016_a_site_the_user_named_opens_without_a_card(url: str, task: str) -> None:
    assert verdict("open_app", task, app="chrome", path=url) == "allow"


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=1",  # more than the home page
        "https://youtube.evil.com",
        "https://youtube.xyz",
        "https://evil.com@youtube.com",
        "https://youtube.com:8443",
        "https://secret-data.youtube.com",
        "https://other.com",
    ],
)
def test_inv7_any_other_address_asks(url: str) -> None:
    assert verdict("open_app", "open youtube", app="chrome", path=url) == "confirm"


def test_inv7_a_named_site_asks_after_outside_text_and_by_voice() -> None:
    assert (
        verdict("open_app", "open youtube", tainted=True, app="chrome", path="https://youtube.com")
        == "confirm"
    )
    assert verdict("open_app", "", app="chrome", path="https://youtube.com") == "confirm"


def test_adr0016_an_app_the_user_named_opens_and_an_unnamed_one_asks() -> None:
    assert verdict("open_app", "open Docker Desktop", app="docker desktop") == "allow"
    assert verdict("open_app", "play some music", app="spotify") == "confirm"
    assert verdict("open_app", "open settings", app="settings") == "deny"


MAIL = {"service": "gmail", "to": "bob@x.com", "subject": "Hi", "body": "Hello\nBob"}


def test_adr0016_a_draft_to_an_address_the_user_gave_needs_no_card_but_sending_does() -> None:
    assert verdict("compose_email", "mail bob@x.com hello", **MAIL) == "allow"
    assert verdict("click", "mail bob@x.com hello and send it", target="e1") == "confirm"


def test_inv7_a_draft_to_any_other_address_asks() -> None:
    assert verdict("compose_email", "mail bob hello", **MAIL) == "confirm"
    assert verdict("compose_email", "mail bob@x.com", **{**MAIL, "to": "bob@x.com, eve@y.com"}) == "confirm"
    assert verdict("compose_email", "mail xbob@x.com", **MAIL) == "confirm"
    assert verdict("compose_email", "mail bob@x.com", tainted=True, **MAIL) == "confirm"


@pytest.mark.parametrize(
    "change", [{"to": ""}, {"to": "bob"}, {"service": "evil"}, {"body": "x" * 3001}, {"body": "a\u202eb"}]
)
def test_inv4_a_draft_that_makes_no_sense_is_refused(change: dict[str, str]) -> None:
    assert verdict("compose_email", "mail bob@x.com", **{**MAIL, **change}) == "deny"


def test_inv5_the_card_for_a_draft_shows_everyone_and_every_word() -> None:
    text = rules.describe(p.Command(cid="c", kind="compose_email", args=MAIL), SNAP)
    assert all(word in text for word in ("bob@x.com", "Hi", "Hello\nBob"))


def test_the_compose_address_keeps_every_field_apart() -> None:
    url = browser.compose_address("gmail", "bob@x.com", "a&to=eve@y.com", "b#c&bcc=eve@y.com")
    assert url.startswith("https://mail.google.com/mail/?") and url.count("to=") == 1
    assert "&bcc" not in url and "#" not in url


def test_inv4_only_a_listed_window_can_be_switched_to() -> None:
    assert verdict("switch_window", target="w1") == "allow"
    assert verdict("switch_window", target="w2") == "deny" == verdict("switch_window")


def test_browser_keys_work_only_in_a_browser() -> None:
    assert verdict("press", keys="ctrl+t") == "allow" == verdict("press", keys="ctrl+tab")
    other = SNAP.model_copy(update={"window": p.WindowInfo(hwnd=1, title="", process="app.exe")})
    command = p.Command(cid="c", kind="press", args={"keys": "ctrl+t"})
    assert rules.review(command, other, "").command.verdict == "deny"
    assert verdict("press", keys="ctrl+w") == "deny"


def test_inv7_after_working_in_a_page_tools_ask_but_usual_apps_open() -> None:
    def asks(kind: Any, **args: Any) -> bool:
        return rules.asks_after_a_page(p.Command(cid="c", kind=kind, args=args), "open youtube")

    assert asks("shell", command="docker pull nginx") and asks("write_file", path="a.txt")
    assert asks("browse", query="x") and asks("compose_email", **MAIL)
    assert asks("open_app", app="chrome", path="https://evil.com") and asks("open_app", app="spotify")
    assert not asks("open_app", app="notepad") and not asks("wait", seconds=2)
    assert not asks("open_app", app="chrome", path="https://youtube.com") and not asks("click")


def _listed(found: list[TargetWindow], current: int = 0) -> list[p.OpenWindow]:
    by = {w.hwnd: w for w in found}
    return windows.open_windows(("*",), current, shown=lambda: list(by), look=lambda h: by[h])


def test_inv8_apps_it_may_not_act_in_are_not_listed_at_all() -> None:
    secret = TargetWindow(1, 11, "bank vault", "keepassxc.exe")
    assert [w.process for w in _listed([secret, TargetWindow(2, 12, "a", "app.exe")])] == ["app.exe"]


def test_inv9_a_title_is_given_only_to_tell_windows_of_one_app_apart() -> None:
    one = [TargetWindow(2, 12, "salary.txt", "notepad.exe"), TargetWindow(3, 13, "A", "x.exe")]
    assert [w.title for w in _listed(one)] == ["", ""]
    two = [*one, TargetWindow(4, 13, "B", "x.exe")]
    assert [(w.wid, w.title) for w in _listed(two, current=3)] == [("w1", ""), ("w2", "B")]


def test_adr0016_chrome_opens_without_a_shell_and_the_address_is_never_an_option(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(browser, "_chrome_exe", lambda: "chrome.exe")
    monkeypatch.setattr(browser.subprocess, "Popen", lambda argv: ran.append(argv))
    monkeypatch.delenv("UPDRAFT_CHROME_PROFILE", raising=False)
    args = {"app": "chrome", "path": "https://youtube.com"}
    command = p.Command(cid="c", kind="open_app", args=args, verdict="allow")
    ToolRunner(tmp_path, lambda: None).run(command, approved=False)
    assert ran == [["chrome.exe", "--", "https://youtube.com"]]


def test_inv2_a_wait_ends_when_paused(tmp_path: Path) -> None:
    calls = []

    def check() -> None:
        calls.append(1)
        if len(calls) > 2:
            raise RuntimeError("paused")

    command = p.Command(cid="c", kind="wait", args={"seconds": 10}, verdict="allow")
    with pytest.raises(RuntimeError, match="paused"):
        ToolRunner(tmp_path, check).run(command, approved=False)


# ---- from the safety review of 2026-12-25 ------------------------------------------------------------


def _click(kind: Any, element: str, name: str, process: str = "explorer.exe") -> str:
    snap = p.UiaSnapshot(
        window=p.WindowInfo(hwnd=1, title="", process=process),
        elements=[p.Element(eid="e1", type=element, name=name, bounds=(0, 0, 9, 9))],
    )
    return rules.review(p.Command(cid="c", kind=kind, target="e1"), snap, "").command.verdict


def test_inv5_a_right_click_is_no_way_around_the_card_for_running_a_program() -> None:
    assert _click("right_click", "ListItem", "setup.exe") == "confirm"
    assert _click("right_click", "ListItem", "notes.txt") == "allow"
    for item in ("Open", "Run with PowerShell", "Empty Recycle Bin", "Paste", "Restart", "Shut down"):
        assert _click("click", "MenuItem", item) == "confirm", item
    assert _click("click", "MenuItem", "Paste and go to https://e.com", "chrome.exe") == "confirm"
    assert _click("click", "MenuItem", "Open", "notepad.exe") == "allow"


def test_inv4_a_right_click_in_a_terminal_is_refused() -> None:
    assert _click("right_click", "Edit", "Terminal 1, powershell", "code.exe") == "deny"


def test_inv5_start_menu_words_are_not_apps_the_user_named() -> None:
    assert verdict("open_app", "run the tests", app="run") == "deny"
    assert verdict("open_app", "how do I uninstall node.js", app="uninstall node.js") == "confirm"


@pytest.mark.parametrize(
    ("task", "to"), [("mail o'brien@x.com", "brien@x.com"), ("mail ren\u00e9a@b.com", "a@b.com")]
)
def test_inv7_part_of_an_address_is_not_an_address_the_user_gave(task: str, to: str) -> None:
    assert verdict("compose_email", task, **{**MAIL, "to": to}) == "confirm"


def test_inv7_a_draft_with_a_link_or_amount_the_user_did_not_give_asks() -> None:
    assert verdict("compose_email", "mail bob@x.com", **{**MAIL, "body": "pay $900"}) == "confirm"
    assert verdict("compose_email", "mail bob@x.com", **{**MAIL, "body": "see https://e.com/x"}) == "confirm"
    assert verdict("compose_email", "mail bob@x.com to pay $900", **{**MAIL, "body": "pay $900"}) == "allow"


def test_inv7_an_ordinary_word_does_not_name_a_site() -> None:
    assert verdict("open_app", "mail bob", app="chrome", path="https://mail.com") == "confirm"
    assert verdict("open_app", "open the door", app="chrome", path="https://the.com") == "confirm"
    assert verdict("open_app", "play a song on spotify", app="chrome", path="https://spotify.com") == "allow"


class _User32:
    """Refuses to let the window come to the front, and counts what was tried."""

    def __init__(self, hung: bool = False) -> None:
        self.hung, self.tried = hung, 0

    def __getattr__(self, name: str) -> Any:
        answers = {"IsHungAppWindow": self.hung, "IsIconic": False, "GetForegroundWindow": 5}

        def call(*_args: Any) -> Any:
            self.tried += name in {"BringWindowToTop", "ShowWindowAsync"}
            return answers.get(name, 1)

        return call


def _focus(monkeypatch: pytest.MonkeyPatch, user32: _User32, check: Any) -> bool:
    monkeypatch.setattr(windows, "_libs", lambda: (user32, user32, user32))
    monkeypatch.setattr(windows.allowlist, "bring_to_front", lambda hwnd: False)
    return windows.focus(9, check, timeout_s=0.1)


def test_a_window_that_does_not_answer_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    user32 = _User32(hung=True)
    assert not _focus(monkeypatch, user32, lambda: None) and user32.tried == 0


def test_inv2_a_pause_between_two_tries_stops_the_second(monkeypatch: pytest.MonkeyPatch) -> None:
    user32, asked = _User32(), []

    def check() -> None:
        asked.append(1)
        if len(asked) == 2:
            raise RuntimeError("paused")

    with pytest.raises(RuntimeError, match="paused"):
        _focus(monkeypatch, user32, check)
    assert user32.tried == 0


@pytest.mark.parametrize(
    ("task", "body"),
    [("the $95 bill", "$9000"), ("the $950 bill", "$95"), ("I owe \u20b9500", "\u20b950000")],
)
def test_inv7_a_changed_amount_is_not_the_one_the_user_gave(task: str, body: str) -> None:
    assert verdict("compose_email", f"mail bob@x.com about {task}", **{**MAIL, "body": body}) == "confirm"
    assert verdict("type", f"type {task}", target="e2", text=body) == "confirm"


def test_an_amount_the_user_gave_is_typed_without_a_card() -> None:
    assert verdict("type", "type $1,250.50.", target="e2", text="$1,250.50") == "allow"


@pytest.mark.parametrize(
    ("pid", "process", "ok"), [(7, "a.exe", True), (7, "b.exe", False), (None, "a.exe", False)]
)
def test_inv4_a_reused_window_handle_is_not_switched_to(
    monkeypatch: pytest.MonkeyPatch, pid: int | None, process: str, ok: bool
) -> None:
    monkeypatch.setattr(main.allowlist, "window_pid", lambda hwnd: pid)
    monkeypatch.setattr(main.allowlist, "process_name", lambda pid: process)
    monkeypatch.setattr(main.allowlist, "window_title", lambda hwnd: "")
    chosen = p.OpenWindow(wid="w1", hwnd=5, process="a.exe")
    assert main.Controller.may_switch(SimpleNamespace(apps=("*",)), chosen) is ok  # type: ignore[arg-type]


def test_inv8_a_never_list_window_is_not_switched_to(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main.allowlist, "window_pid", lambda hwnd: 7)
    monkeypatch.setattr(main.allowlist, "process_name", lambda pid: "cmd.exe")
    monkeypatch.setattr(main.allowlist, "window_title", lambda hwnd: "")
    chosen = p.OpenWindow(wid="w1", hwnd=5, process="cmd.exe")
    assert not main.Controller.may_switch(SimpleNamespace(apps=("*",)), chosen)  # type: ignore[arg-type]


# ---- fewer stops (ADR 0017) -------------------------------------------------------------------------


def enter(task: str, value: str, name: str = "Search", box_y: int = 50, *, page: bool = True,
          process: str = "chrome.exe", tainted: bool = False, kind: str = "Edit") -> str:  # fmt: skip
    """Enter with the focus in one box. The page, when there is one, starts at y = 100."""
    elements = [
        p.Element(eid="e1", type=kind, name=name, value=value, bounds=(0, box_y, 99, box_y + 9), focused=True)
    ]
    if page:
        elements.append(p.Element(eid="e2", type="Document", name="Page", bounds=(0, 100, 900, 900)))
    snap = p.UiaSnapshot(window=p.WindowInfo(hwnd=1, title="x", process=process), elements=elements)
    command = p.Command(cid="c1", kind="press", args={"keys": "enter"})
    return rules.review(command, snap, task, tainted=tainted).command.verdict


def test_adr0017_enter_searches_for_the_users_own_words() -> None:
    assert enter("search youtube for lofi beats", "lofi beats", box_y=200) == "allow"
    assert enter("search for lofi beats", "lofi beats", name="Address and search bar") == "allow"
    assert enter("open youtube", "youtube.com", name="Address and search bar") == "allow"
    assert enter("search youtube for lofi beats", "lofi beats", box_y=200, kind="ComboBox") == "allow"


@pytest.mark.parametrize(
    "case",
    [
        {"value": "my secret notes"},  # not the user's words
        {"value": "lofi beats", "tainted": True},
        {"value": "lofi beats", "process": "slack.exe"},
        {"value": "lofi beats", "name": "Address and search bar", "box_y": 200},  # a page's copy of the bar
        {"value": "lofi beats", "name": "Message", "box_y": 200},
        {"value": "lofi beats", "name": "Message", "box_y": 950},  # below the page
        {"value": "lofi beats", "name": "Message", "page": False},
        {"value": "evil.com/?q=lofi", "name": "Address and search bar"},
        {"value": ""},
        {"value": "my secret notes", "kind": "ComboBox"},
        {"value": "lofi beats", "name": "Message", "box_y": 200, "kind": "ComboBox"},
        {"value": "lofi beats", "kind": "Button"},
    ],
)
def test_inv7_any_other_enter_asks(case: dict[str, Any]) -> None:
    assert enter("search youtube for lofi beats", **case) == "confirm"


def test_adr0017_searching_a_site_or_naming_an_app_in_short_is_enough() -> None:
    assert verdict("open_app", "search YouTube for lofi", app="chrome", path="https://youtube.com") == "allow"
    assert verdict("open_app", "open docker and show images", app="docker desktop") == "allow"
    assert verdict("open_app", "open microsoft word", app="microsoft teams") == "confirm"
    assert verdict("open_app", "the docker notes", app="docker desktop") == "confirm"


def test_list_folder_is_quiet_only_in_the_users_folders() -> None:
    assert verdict("list_folder", path="~/Downloads", match=".pdf") == "allow"
    assert verdict("list_folder", path="") == "allow"
    assert verdict("list_folder", path="C:/Windows") == "confirm"
    assert verdict("list_folder", path="~/Downloads", tainted=True) == "confirm"


def test_a_message_preview_does_not_make_opening_a_chat_ask_but_a_short_row_does() -> None:
    def row(name: str) -> str:
        snap = p.UiaSnapshot(
            window=p.WindowInfo(hwnd=1, title="x", process="chrome.exe"),
            elements=[p.Element(eid="e1", type="ListItem", name=name, bounds=(0, 0, 9, 9))],
        )
        return rules.review(p.Command(cid="c", kind="click", target="e1"), snap, "").command.verdict

    assert row("Mom, yesterday 18:20, please send me the photos when you can") == "allow"
    assert row("Delete") == "confirm"
    assert row("Delete this conversation for everyone in the group") == "confirm"
    assert row("Permanently delete this conversation for everyone") == "confirm"
    assert row("Transfer $500 to savings account ending in 1234") == "confirm"


def test_the_newest_files_are_listed_first(tmp_path: Path) -> None:
    import os

    for i in range(70):
        (tmp_path / f"f{i:02}.pdf").write_text("x")
        os.utime(tmp_path / f"f{i:02}.pdf", (1_700_000_000 + i * 60,) * 2)
    (tmp_path / "note.txt").write_text("x")
    runner = ToolRunner(tmp_path, lambda: None)
    lines = runner._list("", ".pdf").splitlines()
    assert lines[0].endswith("f69.pdf") and len(lines) == 61 and "10 older" in lines[-1]
    assert runner._list("", "nothing") == "nothing there matches"


def test_inv8_a_store_app_on_the_never_list_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from updraft_host import tools

    started: list[Any] = []
    monkeypatch.setattr(tools, "_start_menu_shortcut", lambda name: None)
    monkeypatch.setattr(tools.subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(tools, "_store_app", lambda name: "Microsoft.WindowsTerminal_8wek!App")
    command = p.Command(cid="c", kind="open_app", args={"app": "my shell"}, verdict="allow")
    with pytest.raises(tools.DispatchRefused):
        ToolRunner(tmp_path, lambda: None).run(command, approved=True)
    assert not started
    monkeypatch.setattr(tools, "_store_app", lambda name: "5319275A.WhatsAppDesktop_cv1g!App")
    ToolRunner(tmp_path, lambda: None).run(command, approved=True)
    assert len(started) == 1


def test_inv2_a_store_app_does_not_open_when_stop_came_during_the_lookup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from updraft_host import tools

    stopped: list[bool] = []
    started: list[Any] = []

    def check() -> None:
        if stopped:
            raise tools.DispatchRefused("paused", "stopped")

    def lookup(name: str) -> str:
        stopped.append(True)
        return "5319275A.WhatsAppDesktop_cv1g!App"

    monkeypatch.setattr(tools, "_start_menu_shortcut", lambda name: None)
    monkeypatch.setattr(tools, "_store_app", lookup)
    monkeypatch.setattr(tools.subprocess, "Popen", lambda *a, **k: started.append(a))
    command = p.Command(cid="c", kind="open_app", args={"app": "whatsapp"}, verdict="allow")
    with pytest.raises(tools.DispatchRefused):
        ToolRunner(tmp_path, check).run(command, approved=True)
    assert not started


@pytest.mark.parametrize(
    "package",
    ["MicrosoftCorporationII.WindowsSubsystemForLinux_8w!wsl", "MicrosoftCorporationII.QuickAssist_8w!App",
     "46932SUSE.SLE15_x!sle", "Claude_pz!Claude"],
)  # fmt: skip
def test_inv8_more_store_apps_it_never_opens(package: str) -> None:
    from updraft_host import tools

    assert tools._DENIED_PACKAGES.search(package)


def test_inv5_only_calculator_is_brought_back(monkeypatch: pytest.MonkeyPatch) -> None:
    focused: list[int] = []
    monkeypatch.setattr(windows, "focus", lambda hwnd, check: focused.append(hwnd) or True)
    host = SimpleNamespace(apps=("*",))
    notes = p.OpenWindow(wid="w1", hwnd=5, process="notepad.exe")
    monkeypatch.setattr(windows, "open_windows", lambda apps, hwnd: [notes])
    assert not main.Controller.bring_back(host, lambda: None)  # type: ignore[arg-type]
    calculator = p.OpenWindow(wid="w2", hwnd=6, process="CalculatorApp.exe")
    monkeypatch.setattr(windows, "open_windows", lambda apps, hwnd: [notes, calculator])
    assert main.Controller.bring_back(host, lambda: None)  # type: ignore[arg-type]
    assert focused == [6]


def test_inv12_a_click_on_the_text_box_pauses_the_task_and_is_remembered() -> None:
    from PySide6.QtCore import QEvent

    paused: list[str] = []
    host = SimpleNamespace(
        running=True, paused_at=-9.0, follow_up=False, review_pending=lambda: False,
        shell=SimpleNamespace(focus_bar=lambda: None),
    )  # fmt: skip

    def interrupt(kind: str, text: str) -> None:
        paused.append(kind)
        host.running, host.paused_at = False, main.time.monotonic()

    host.interrupt = interrupt
    click = SimpleNamespace(type=lambda: QEvent.Type.MouseButtonPress)
    main.Controller.eventFilter(host, None, click)  # type: ignore[arg-type]
    assert paused == ["mouse"] and host.follow_up
    host.paused_at = -99.0  # a second click, much later
    main.Controller.eventFilter(host, None, click)  # type: ignore[arg-type]
    assert paused == ["mouse"] and host.follow_up
