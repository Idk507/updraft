"""Everyday requests that failed or were reported wrongly: drags, media keys, zipping, opening folders."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host import journal, tools
from updraft_host.__main__ import Controller
from updraft_host.input import executor
from updraft_host.input.executor import Precondition
from updraft_host.receipts import NOTHING_RAN, TROUBLE, Outcome, Receipts, describe
from updraft_host.tools import ToolRunner
from updraft_protocol import rules

pytestmark = pytest.mark.safety


def screen(*names: str, process: str = "app.exe", focused: str = "") -> p.UiaSnapshot:
    return p.UiaSnapshot(
        window=p.WindowInfo(hwnd=1, title="t", process=process),
        elements=[
            p.Element(eid=f"e{i}", type="ListItem", name=name, bounds=(0, 0, 9, 9), focused=name == focused)
            for i, name in enumerate(names, 1)
        ],
    )


def verdict(kind: Any, snapshot: p.UiaSnapshot | None = None, *, tainted: bool = False, **args: Any) -> str:
    command = p.Command(cid="c", kind=kind, args=args)
    return rules.review(command, snapshot or screen(), "task", tainted=tainted).command.verdict


# ---- the engine's own words ----


def test_the_engines_own_reply_gets_no_note_but_a_model_claim_does() -> None:
    text = "Saved. Routine 'morning' was updated."
    assert Receipts().answer(text, own=True) == text
    assert NOTHING_RAN in Receipts().answer(text)


def test_the_host_remembers_whose_words_the_last_reply_was() -> None:
    class Host:
        on_message = Controller.on_message
        running, last_say, last_own = True, "", False

        def message(self, text: str) -> None:
            pass

    host: Any = Host()
    host.on_message(p.Say(text="Saved.", own=True))
    assert (host.last_say, host.last_own) == ("Saved.", True)
    host.on_message(p.Say(text="I saved it."))
    assert host.last_own is False


# ---- drags ----


def drag(cid: str, to: str, target: str = "e1") -> p.Command:
    return p.Command(cid=cid, kind="drag", target=target, args={"to": to})


def test_a_drag_from_an_unknown_control_is_still_called_a_drag() -> None:
    assert describe(drag("c", "e2", target="e9"), screen("a.txt")) == "drag an unknown control"


@pytest.mark.parametrize(
    ("first", "source", "to", "second", "troubled"),
    [
        (Outcome.DONE, "a.txt", "e9", Outcome.REFUSED, False),
        (Outcome.FAILED, "a.txt", "e9", Outcome.REFUSED, True),
        (Outcome.DONE, "b.txt", "e9", Outcome.REFUSED, True),  # another file was never moved
        (Outcome.DONE, "a.txt", "e2", Outcome.REFUSED, True),  # the place exists: a real refusal
        (Outcome.DONE, "a.txt", "e9", Outcome.DECLINED, True),
        (Outcome.DONE, "", "e9", Outcome.REFUSED, True),  # no name: nobody can tell it is the same one
    ],
)
def test_inv10_only_a_pointless_second_drag_is_no_trouble_and_it_stays_listed(
    first: Outcome, source: str, to: str, second: Outcome, troubled: bool
) -> None:
    receipts = Receipts()
    receipts.add(drag("c1", "e2"), screen(source if not source else "a.txt", "Archive"))
    receipts.dispatched("c1")
    receipts.settle("c1", first)
    receipts.add(drag("c2", to), screen(source, "Archive"))
    receipts.settle("c2", second)
    shown = receipts.answer("Moved it.")
    assert receipts.troubled is troubled and (TROUBLE in shown) is troubled
    assert second.value in shown


def test_inv10_a_refused_drag_before_the_one_that_worked_is_still_trouble() -> None:
    receipts = Receipts()
    receipts.add(drag("c1", "e9"), screen("a.txt", "Archive"))
    receipts.settle("c1", Outcome.REFUSED)
    receipts.add(drag("c2", "e2"), screen("a.txt", "Archive"))
    receipts.settle("c2", Outcome.DONE)
    assert receipts.troubled


# ---- opening folders and files ----


@pytest.mark.parametrize("path", ["~/Downloads", "~/Documents/Bills", "~\\Desktop\\", "demo"])
def test_explorer_opens_the_users_own_folders_without_asking(path: str) -> None:
    assert verdict("open_app", app="explorer", path=path) == "allow"
    assert verdict("open_app", tainted=True, app="explorer", path=path) == "confirm"


@pytest.mark.parametrize(
    ("app", "path"),
    [
        ("explorer", "~/Downloads/a.pdf"), ("explorer", "~/Downloads/setup.exe"),
        ("explorer", "~/Downloads/setup.exe/"), ("explorer", "~/AppData"), ("explorer", "~/Downloads/../x"),
        ("explorer", "C:\\Windows"), ("explorer", "C:\\Users\\someone-else\\Downloads"),
        ("vscode", "~/Downloads"), ("notepad", "~/Documents"),
    ],
)  # fmt: skip
def test_inv5_files_other_places_and_other_apps_still_ask(app: str, path: str) -> None:
    assert verdict("open_app", app=app, path=path) == "confirm"


@pytest.mark.parametrize(
    ("app", "path"),
    [
        ("excel", "a.xlsx"),
        ("spotify", "https://x.com"),
        ("notepad", "https://x.com"),
        ("calculator", "a.txt"),
    ],
)
def test_a_file_an_app_cannot_take_is_said_not_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: str, path: str
) -> None:
    def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("something was started")

    monkeypatch.setattr(tools, "_start_menu_shortcut", never)
    monkeypatch.setattr(tools.subprocess, "Popen", never)
    monkeypatch.setattr(tools.os, "startfile", never)
    runner = ToolRunner(tmp_path, lambda: None, home=tmp_path)
    command = p.Command(cid="c", kind="open_app", args={"app": app, "path": path}, verdict="confirm")
    with pytest.raises(
        Precondition, match="only open a file or folder with explorer, vscode, notepad, paint"
    ):
        runner.run(command, approved=True)
    assert not runner.started


# ---- keys ----


@pytest.mark.parametrize(
    ("keys", "code"), [("medianext", 0xB0), ("mediaprev", 0xB1), ("mediaplaypause", 0xB3)]
)
def test_media_keys_need_no_card_and_send_their_own_code(keys: str, code: int) -> None:
    assert verdict("press", keys=keys) == "allow"
    assert [event.ki.wVk for event in executor.combo_events(keys)] == [code, code]
    assert journal.safe_to_repeat(p.Command(cid="c", kind="press", args={"keys": keys}))


def test_print_works_in_a_browser_only() -> None:
    assert verdict("press", screen(process="chrome.exe"), keys="ctrl+p") == "allow"
    assert verdict("press", screen(process="winword.exe"), keys="ctrl+p") == "deny"
    assert [event.ki.wVk for event in executor.combo_events("ctrl+p")] == [0x11, 0x50, 0x50, 0x11]


def test_inv5_copying_asks_and_is_refused_in_a_terminal() -> None:
    assert verdict("press", screen("Notes", focused="Notes"), keys="ctrl+c") == "confirm"
    assert verdict("press", keys="ctrl+c") == "confirm"
    assert verdict("press", screen("Terminal 1", focused="Terminal 1"), keys="ctrl+c") == "deny"
    assert [event.ki.wVk for event in executor.combo_events("ctrl+c")] == [0x11, 0x43, 0x43, 0x11]


def test_inv7_pasting_stays_off_the_list() -> None:
    assert verdict("press", screen(process="chrome.exe"), keys="ctrl+v") == "deny"
    with pytest.raises(Precondition):
        executor.combo_events("ctrl+v")


# ---- commands ----


@pytest.mark.parametrize(
    "line",
    [
        "Compress-Archive reports reports.zip", "Compress-Archive -Path reports -DestinationPath out/r.zip",
        "Compress-Archive -LiteralPath 'my notes.txt' -DestinationPath \"my notes.zip\"",
        "rundll32.exe user32.dll,LockWorkStation",
    ],
)  # fmt: skip
def test_zipping_and_locking_run_without_a_card(line: str) -> None:
    assert verdict("shell", command=line) == "allow"
    assert verdict("shell", tainted=True, command=line) == "confirm"


@pytest.mark.parametrize(
    "line",
    [
        "Compress-Archive a b.zip -Force", "Compress-Archive a b.zip -Update",
        "Compress-Archive -Force a b.zip",
        "Compress-Archive a ..\\b.zip", "Compress-Archive C:\\x b.zip", "Compress-Archive ~/Documents b.zip",
        "Compress-Archive a ~/Desktop/b.zip", "Compress-Archive '~/Documents' b.zip",
        "Compress-Archive .ssh b.zip", "Compress-Archive a/.git b.zip", "Compress-Archive * b.zip",
        "Compress-Archive a b.ps1", "Compress-Archive a, c b.zip", "Compress-Archive a b.zip; calc",
        "Compress-Archive \\\\server\\x b.zip", "Compress-Archive $x b.zip", "Compress-Archive a",
        "rundll32.exe user32.dll,LockWorkStation x", "rundll32.exe  user32.dll,LockWorkStation",
        "rundll32.exe user32.dll,SwapMouseButton", "rundll32.exe evil.dll,LockWorkStation",
        "rundll32.exe user32xdll,LockWorkStation", "RUNDLL32.exe user32.dll,LockWorkStation",
    ],
)  # fmt: skip
def test_inv5_other_forms_of_them_still_ask(line: str) -> None:
    assert verdict("shell", command=line) == "confirm"
