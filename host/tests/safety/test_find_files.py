"""Finding files: the user's own folders, names and dates only, and what it finds is outside text."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft import planner
from updraft_host.input.gate import DispatchRefused
from updraft_host.tools import ToolRunner, find
from updraft_protocol import rules

SNAP = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


def review(tainted: bool = False, **args: Any) -> str:
    command = p.Command(cid="c1", kind="find_files", args=args)
    return rules.review(command, SNAP, "find it", tainted=tainted).command.verdict


def put(home: Path, path: str, days_old: float = 0) -> Path:
    target = home / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("secret contents")
    if days_old:
        when = target.stat().st_mtime - days_old * 86400
        os.utime(target, (when, when))
    return target


def run(tmp_path: Path, **args: Any) -> str:
    runner = ToolRunner(tmp_path / "work", lambda: None, home=tmp_path / "home")
    command = p.Command(cid="c1", kind="find_files", args=args, verdict="allow")
    return runner.run(command, approved=False)


def test_it_looks_in_the_four_folders_and_onedrive_by_name_and_date(tmp_path: Path) -> None:
    home = tmp_path / "home"
    put(home, "Documents/My_Resume_2026.pdf")
    put(home, "OneDrive/Desktop/resume-old.docx", days_old=40)
    put(home, "Downloads/deep/er/resume.txt", days_old=2)
    put(home, "Music/resume.mp3")
    put(home, "AppData/resume.pdf")
    put(home, "OneDrive - Contoso/Documents/resume.pdf")
    out = run(tmp_path, name="resume")
    assert "~/Documents/My_Resume_2026.pdf" in out and "resume.txt" in out and "resume-old.docx" in out
    assert "resume.mp3" not in out and "AppData\\resume" not in out and "Contoso" not in out
    assert out.index("My_Resume") < out.index("resume.txt") < out.index("resume-old")
    assert "secret contents" not in out
    recent = run(tmp_path, name="resume", days=7)
    assert "resume-old" not in recent and "resume.txt" in recent
    assert "resume.txt" not in run(tmp_path, name="resume", kind="pdf")
    assert "nothing by that name" in run(tmp_path, name="passport")


def test_updrafts_own_and_hidden_names_are_skipped(tmp_path: Path) -> None:
    put(tmp_path / "home", "Documents/.updraft/notes.txt")
    put(tmp_path / "home", "Documents/~$notes.docx")
    assert "nothing by that name" in run(tmp_path, name="notes")


@pytest.mark.safety
def test_inv4_a_junction_out_of_the_folders_is_not_followed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    put(tmp_path, "elsewhere/private-invoice.pdf")
    (home / "Documents").mkdir(parents=True)
    for link in (home / "Documents" / "out", home / "Downloads"):
        made = subprocess.run(  # noqa: S603
            ["cmd", "/c", "mklink", "/J", str(link), str(tmp_path / "elsewhere")],  # noqa: S607
            capture_output=True,
        )
        if made.returncode != 0:
            pytest.skip("cannot make a junction here")
    assert "nothing by that name" in run(tmp_path, name="invoice")


def test_results_are_capped_and_a_slow_search_says_so(tmp_path: Path) -> None:
    for number in range(find.MAX_RESULTS + 5):
        put(tmp_path / "home", f"Desktop/bill{number}.txt")
    assert "... and 5 older ones" in run(tmp_path, name="bill")
    found, total, complete = find.search([tmp_path / "home" / "Desktop"], "bill", "", 0, lambda: None, -1)
    assert not found and not total and not complete


@pytest.mark.safety
def test_inv2_a_search_stops_with_the_task(tmp_path: Path) -> None:
    put(tmp_path / "home", "Desktop/a.txt")

    def paused() -> None:
        raise DispatchRefused("paused", "stopped")

    with pytest.raises(DispatchRefused):
        find.search([tmp_path / "home" / "Desktop"], "a", "", 0, paused)


def test_looking_needs_no_card() -> None:
    assert review(name="resume") == "allow"
    assert review(name="", kind="image", days=7) == "allow"


@pytest.mark.safety
def test_inv7_what_is_found_is_outside_text_and_then_even_looking_asks() -> None:
    assert rules.taints("find_files", {"name": "resume"})
    assert review(tainted=True, name="resume") == "confirm"


@pytest.mark.safety
@pytest.mark.parametrize(
    "args",
    [
        {},
        {"name": "x", "kind": "passwords"},
        {"name": "x", "days": -1},
        {"name": "x", "days": "7"},
        {"name": "updraft-memory"},
        {"name": "x" * 201},
    ],
)
def test_inv4_a_search_that_makes_no_sense_is_refused(args: dict[str, Any]) -> None:
    assert review(**args) == "deny"


def test_the_models_type_becomes_the_file_kind() -> None:
    answer = '{"kind":"find_files","name":"invoice","type":"PDF","days":7,"say":"Looking"}'
    step = planner.parse(answer, "c1")
    assert step.command.args == {"name": "invoice", "kind": "pdf", "days": 7}


@pytest.mark.safety
def test_inv9_a_name_that_carries_a_secret_is_not_sent(tmp_path: Path) -> None:
    put(tmp_path / "home", "Documents/wifi password hunter2.txt")
    put(tmp_path / "home", "Documents/passwords.txt")
    said = run(tmp_path, name="password")
    assert "hunter2" not in said and "<name hidden" in said and "passwords.txt" in said


@pytest.mark.safety
def test_inv4_a_search_nobody_asked_for_asks_first() -> None:
    command = p.Command(cid="c1", kind="find_files", args={"name": "", "kind": "image"})
    assert rules.review(command, SNAP, "add 2 and 3 in calculator").command.verdict == "confirm"


def test_a_company_onedrive_under_the_plain_name_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(tmp_path / "home", "OneDrive/Documents/plan.txt")
    monkeypatch.setenv("OneDriveCommercial", str((tmp_path / "home" / "OneDrive").resolve()))
    assert "plan.txt" not in run(tmp_path, name="plan")


@pytest.mark.safety
def test_inv9_a_listing_hides_the_same_names(tmp_path: Path) -> None:
    put(tmp_path / "home", "Documents/wifi password hunter2.txt")
    put(tmp_path / "home", "Documents/pin1234.txt")
    runner = ToolRunner(tmp_path / "work", lambda: None, home=tmp_path / "home")
    args = {"path": str(tmp_path / "home" / "Documents")}
    said = runner.run(p.Command(cid="c1", kind="list_folder", args=args, verdict="allow"), approved=True)
    assert "hunter2" not in said and "1234" not in said
