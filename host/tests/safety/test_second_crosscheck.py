"""Fixes from the second set of everyday requests: redirecting, long paragraphs, sizes, volume, Edge."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import updraft_protocol as p
from updraft_host import __main__ as main
from updraft_host.input import allowlist, executor
from updraft_host.input.allowlist import TargetWindow
from updraft_host.tools import ToolRunner
from updraft_host.uia import live, windows
from updraft_protocol import rules

pytestmark = pytest.mark.safety


def review(kind: str, task: str = "", tainted: bool = False, **args: object) -> str:
    edit = p.Element(eid="e1", type="Edit", name="x", value="", bounds=(0, 0, 9, 9), focused=True)
    snap = p.UiaSnapshot(window=p.WindowInfo(hwnd=1, title="t", process="chrome.exe"), elements=[edit])
    command = p.Command(cid="c", kind=kind, args=args)  # type: ignore[arg-type]
    return rules.review(command, snap, task, tainted=tainted).command.verdict


@pytest.mark.parametrize("key", ["volumeup", "volumedown", "volumemute"])
def test_volume_keys_need_no_card_and_can_be_sent(key: str) -> None:
    assert review("press", keys=key) == "allow"
    assert executor.combo_events(key)


def test_my_calendar_opens_and_still_asks_after_outside_text() -> None:
    url = "https://calendar.google.com"
    task = "open my calendar in chrome"
    assert review("open_app", task, app="chrome", path=url) == "allow"
    assert review("open_app", task, tainted=True, app="chrome", path=url) == "confirm"
    assert review("open_app", task, app="chrome", path=url + "/x?q=1") == "confirm"


def test_use_edge_names_microsoft_edge() -> None:
    assert review("open_app", "no, use Edge instead", app="microsoft edge") == "allow"
    assert review("open_app", "show the edge of town", app="microsoft edge") == "confirm"
    assert review("open_app", "use word", app="microsoft edge") == "confirm"


def test_an_app_already_in_front_is_recognised_by_its_other_name() -> None:
    for app, process in (("whatsapp", "WhatsApp.Root.exe"), ("word", "WINWORD.EXE"), ("edge", "msedge.exe")):
        window = TargetWindow(1, 2, "t", process)
        assert allowlist.is_opened_window(window, app, 1, ("*",))
        assert not allowlist.is_opened_window(window, "paint shop", 1, ("*",))


def test_a_long_paragraph_is_read_whole_and_cut_visibly_past_the_limit() -> None:
    para = "word " * 150
    assert live._name_of(SimpleNamespace(Name=para), "Text") == para
    cut = live._name_of(SimpleNamespace(Name="y" * 5000), "Text")
    assert len(cut) == live.MAX_TEXT_NAME and cut.endswith("\u2026")
    assert len(live._name_of(SimpleNamespace(Name="y" * 5000), "Button")) == live.MAX_VALUE


def test_the_biggest_is_listed_first_with_folders_counted(tmp_path: Path) -> None:
    (tmp_path / "old-big.zip").write_bytes(b"x" * 3_000_000)
    os.utime(tmp_path / "old-big.zip", (1_000_000_000,) * 2)
    (tmp_path / "pics").mkdir()
    (tmp_path / "pics" / "a.jpg").write_bytes(b"x" * 5_000_000)
    for i in range(70):
        (tmp_path / f"n{i}.txt").write_text("x")
    lines = ToolRunner(tmp_path, lambda: None)._list("", "", True).splitlines()
    assert "5 MB folder  pics" in lines[0] and lines[1].endswith("old-big.zip")
    assert "smaller ones" in lines[-1]


def test_a_folder_count_stops_when_time_is_up(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("x" * 10)
    runner = ToolRunner(tmp_path, lambda: None)
    assert runner._folder_size(str(tmp_path), time.monotonic() - 1) == 0
    assert runner._folder_size(str(tmp_path), time.monotonic() + 5) == 10


def test_a_cancelled_card_lets_what_is_typed_next_add_to_the_task() -> None:
    interrupted: list[str] = []
    host = SimpleNamespace(
        audit=SimpleNamespace(write=lambda *a, **k: None),
        pending={"c": None}, running=True, card=1, paused_at=-9.0, undo=None,
        receipts=SimpleNamespace(settle=lambda *a: None),
        link=SimpleNamespace(send=lambda _: None),
        interrupt=lambda kind, text: interrupted.append(kind),
    )  # fmt: skip
    main.Controller.on_cancelled(host, "c", "user")  # type: ignore[arg-type]
    assert interrupted and time.monotonic() - host.paused_at < main.REDIRECT_S


def test_a_lost_window_still_lists_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    other = p.OpenWindow(wid="w1", hwnd=5, process="notepad.exe")
    monkeypatch.setattr(windows, "open_windows", lambda apps, hwnd: [other])
    sent: list[p.UiaSnapshot] = []
    host = SimpleNamespace(
        run_id=1, running=True, apps=("*",), target=1, acted=False, saw_page=False,
        audit=SimpleNamespace(write=lambda *a, **k: None),
        unsure=SimpleNamespace(lines=lambda: []), link=SimpleNamespace(send=sent.append),
    )  # fmt: skip
    main.Controller.on_snapshot(host, 1, None, "gone")  # type: ignore[arg-type]
    assert sent[0].windows == [other]


@pytest.mark.skipif(os.name != "nt", reason="junctions")
def test_inv7_a_junction_is_listed_but_never_sized_through(tmp_path: Path) -> None:
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "big.bin").write_bytes(b"x" * 9_000_000)
    work = tmp_path / "work"
    work.mkdir()
    _winapi.CreateJunction(str(outside), str(work / "link"))
    assert "0 MB folder  link" in ToolRunner(work, lambda: None)._list("", "", True)


def test_inv2_a_stop_is_seen_between_files(tmp_path: Path) -> None:
    for i in range(50):
        (tmp_path / f"f{i}").write_text("x")
    calls: list[int] = []
    ToolRunner(tmp_path, lambda: calls.append(1))._folder_size(str(tmp_path), time.monotonic() + 5)
    assert len(calls) > 50


@pytest.mark.parametrize(("kind", "kept"), [("stop_button", False), ("esc_esc", False), ("mouse", True)])
def test_inv12_only_a_mouse_pause_lets_the_next_words_add_to_the_task(kind: str, kept: bool) -> None:
    host = SimpleNamespace(
        running=False, paused_at=time.monotonic(), follow_up=True, run_id=1, starting=False,
        pending={}, card=None, message=lambda _: None, readout=SimpleNamespace(stop=lambda: None),
        guard=SimpleNamespace(disarm=lambda: None), unsure=SimpleNamespace(stop=lambda: None),
        link=SimpleNamespace(send=lambda _: None),
        shell=SimpleNamespace(pause=lambda: None, cursor=SimpleNamespace(set_state=lambda _: None)),
    )  # fmt: skip
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(main.winapi, "set_pause_event", lambda: None)
        main.Controller.interrupt(host, kind, "x")  # type: ignore[arg-type]
    assert host.follow_up is kept


def test_two_long_paragraphs_with_the_same_start_are_both_kept() -> None:
    assert not live._says("a" * 300 + "one", "Text", "a" * 300 + "two")
    assert live._says("a" * 300 + "one", "Button", "a" * 300 + "two")


def test_long_paragraphs_have_a_total_limit_in_the_prompt() -> None:
    from updraft import planner

    elements = [p.Element(eid=f"e{i}", type="Text", name="z" * 1000, bounds=(0, 0, 9, 9)) for i in range(250)]
    snap = p.UiaSnapshot(window=p.WindowInfo(hwnd=1, title="t", process="a.exe"), elements=elements)
    user = planner.render("x", [], snap)[1]["content"]
    assert "z" * 1000 in user and len(user) < 80_000
