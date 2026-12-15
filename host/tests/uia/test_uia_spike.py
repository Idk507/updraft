from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from updraft_host.uia.spike import (
    CoverageReport,
    Target,
    UiaElement,
    coverage,
    main,
    walk_tree,
)


class FakeControl:
    """Mimics the few uiautomation.Control attributes the spike is allowed to touch."""

    def __init__(
        self,
        name: str,
        automation_id: str = "",
        control_type: str = "ButtonControl",
        *,
        password: bool = False,
        children: list[FakeControl] | None = None,
    ) -> None:
        self._name = name
        self.AutomationId = automation_id
        self.ControlTypeName = control_type
        self.IsPassword = password
        self._children = children or []

    @property
    def Name(self) -> str:
        if self.IsPassword:
            raise AssertionError("the name of a password field was read")
        return self._name

    def GetChildren(self) -> list[FakeControl]:
        return self._children


def _elements(*names: str) -> list[UiaElement]:
    return [UiaElement(name=n, automation_id="", control_type="Button", is_password=False) for n in names]


def test_all_targets_found_by_name_passes() -> None:
    report = coverage([Target("Save"), Target("Send")], _elements("Save", "Send", "Extra"))
    assert report.resolved_by_name == 2
    assert report.coverage_by_name == 1.0
    assert report.verdict == "PASS"
    assert report.unresolved == ()


def test_sixty_percent_is_the_gate_boundary() -> None:
    labels = [f"T{i}" for i in range(10)]
    targets = [Target(label) for label in labels]
    assert coverage(targets, _elements(*labels[:6])).verdict == "PASS"
    assert coverage(targets, _elements(*labels[:5])).verdict == "FAIL"


def test_names_match_ignoring_case_and_surrounding_space() -> None:
    report = coverage([Target("Save")], _elements("  save "))
    assert report.resolved_by_name == 1


def test_automation_id_matches_are_counted_separately_from_names() -> None:
    elements = [UiaElement("", "btnSave", "Button", False)]
    report = coverage([Target("Save", automation_id="btnSave")], elements)
    assert report.resolved_by_name == 0
    assert report.resolved_by_id == 1
    assert report.unresolved == ("Save",)


def test_qt_style_dotted_automation_ids_match_on_their_last_segment() -> None:
    elements = [UiaElement("", "QApplication.win.QWidget.btnSave", "Button", False)]
    assert coverage([Target("Save", automation_id="btnSave")], elements).resolved_by_id == 1
    assert coverage([Target("Save", automation_id="Save")], elements).resolved_by_id == 0


def test_unresolved_labels_come_from_targets_not_from_the_screen() -> None:
    report = coverage([Target("Pay now")], _elements("Some private email subject"))
    assert report.unresolved == ("Pay now",)


@pytest.mark.safety
def test_inv8_password_fields_never_resolve_a_target_and_are_counted() -> None:
    elements = [UiaElement("", "txtPassword", "Edit", True), UiaElement("Password", "", "Text", False)]
    report = coverage([Target("Password", automation_id="txtPassword")], elements)
    assert report.skipped_password_fields == 1
    assert report.resolved_by_id == 0
    assert report.resolved_by_name == 1  # the plain label matches, the password field itself does not


@pytest.mark.safety
def test_inv8_walk_never_reads_the_name_of_a_password_field() -> None:
    root = FakeControl(
        "Window",
        control_type="WindowControl",
        children=[
            FakeControl("Save", "btnSave"),
            FakeControl("secret hint", "txtPassword", "EditControl", password=True),
        ],
    )
    elements = walk_tree(root, max_depth=4)
    assert [e.name for e in elements] == ["Save", ""]
    assert elements[1].is_password


def test_walk_respects_the_depth_limit() -> None:
    deep = FakeControl("c", children=[FakeControl("d")])
    root = FakeControl("a", children=[FakeControl("b", children=[deep])])
    assert [e.name for e in walk_tree(root, max_depth=1)] == ["b"]
    assert [e.name for e in walk_tree(root, max_depth=3)] == ["b", "c", "d"]


def test_cli_prints_one_json_line_with_counts_and_unresolved_target_labels(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_snapshot(window: str, max_depth: int) -> list[UiaElement]:
        return _elements("Save")

    code = main(["--target", "Save", "--target", "Send"], snapshot_fn=fake_snapshot)
    record: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert code == 0
    assert record["event"] == "uia_coverage"
    assert record["unresolved"] == ["Send"]
    assert record["verdict"] == "FAIL"


def test_cli_without_targets_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([], snapshot_fn=lambda w, d: []) == 2
    assert "--target" in capsys.readouterr().err


def test_cli_reports_a_missing_window_without_a_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    def missing(window: str, max_depth: int) -> list[UiaElement]:
        raise LookupError("no such window")

    assert main(["--target", "Save"], snapshot_fn=missing) == 1
    assert json.loads(capsys.readouterr().out)["event"] == "error"


def test_report_is_plain_data() -> None:
    report = coverage([Target("A")], [])
    assert isinstance(report, CoverageReport)
    for value in vars(report).values():
        assert isinstance(value, int | float | str | tuple)


@pytest.mark.desktop
@pytest.mark.skipif(
    not os.environ.get("UPDRAFT_DESKTOP"), reason="needs a real desktop; set UPDRAFT_DESKTOP=1"
)
def test_fixture_app_is_at_least_90_percent_resolvable_by_name() -> None:
    host = Path(__file__).resolve().parents[2]
    # Other test modules set QT_QPA_PLATFORM=offscreen for themselves; this test needs a real window.
    env = {**os.environ, "QT_QPA_PLATFORM": "windows"}
    proc = subprocess.Popen([sys.executable, str(host / "fixture" / "app.py")], env=env)  # noqa: S603
    try:
        deadline = time.monotonic() + 20
        code = 1
        while time.monotonic() < deadline and code != 0:
            time.sleep(1)
            code = main(["--fixture", "--min-coverage", "0.9"])
        assert code == 0
    finally:
        proc.terminate()
        proc.wait(timeout=10)
