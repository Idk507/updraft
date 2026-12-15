from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from updraft_host.ui.qa import samples
from updraft_host.ui.qa.checks import (
    Finding,
    check_interactive_chrome_flags,
    check_passive_overlay_flags,
    contrast_ratio,
)
from updraft_host.ui.qa.matrix import Scenario, run_matrix


@pytest.fixture(scope="module", autouse=True)
def _app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


def _errors(factory: Callable[[Scenario], QWidget], **kwargs: object) -> list[Finding]:
    return [f for f in run_matrix(factory, **kwargs) if f.severity == "error"]  # type: ignore[arg-type]


def _kinds(findings: list[Finding]) -> set[str]:
    return {f.check for f in findings}


def test_contrast_ratio_matches_the_wcag_reference_values() -> None:
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio((120, 120, 120), (120, 120, 120)) == pytest.approx(1.0)


def test_the_harness_never_runs_with_boxes_for_glyphs() -> None:
    """The offscreen platform has no fonts; without ensure_fonts every check would be vacuous."""
    from PySide6.QtGui import QFontDatabase
    from updraft_host.ui.qa.matrix import ensure_fonts

    assert ensure_fonts() > 0
    assert QFontDatabase.families()


def test_text_is_really_drawn_so_a_missing_label_would_be_noticed() -> None:
    from updraft_host.ui.qa.checks import text_contrast, window_pixels

    run_matrix(samples.good_window, themes=("light",), texts=("en",))  # loads fonts
    widget = samples.good_window(Scenario(1.0, "light", "en"))
    widget.show()
    QApplication.processEvents()
    pixels, _ = window_pixels(widget)
    save = widget.findChild(QWidget, "save")
    assert save is not None
    top_left = save.mapTo(widget, save.rect().topLeft())
    region = pixels[
        top_left.y() + 6 : top_left.y() + save.height() - 6,
        top_left.x() + 6 : top_left.x() + save.width() - 6,
    ]
    ratio = text_contrast(region)
    assert ratio is not None
    assert ratio > 4.5
    widget.close()


def test_scenario_text_sets_are_distinct_and_deterministic() -> None:
    en, long, cjk, rtl = (Scenario(1.0, "light", t) for t in ("en", "long", "cjk", "rtl"))
    assert en.t("Save") == "Save"
    assert len(long.t("Save")) > 4 * len("Save")
    assert cjk.t("Save") == cjk.t("Save") != "Save"
    assert any("؀" <= ch <= "ۿ" for ch in rtl.t("Save"))


def test_the_reference_window_passes_every_check_in_every_theme_and_text_set() -> None:
    assert _errors(samples.good_window) == []


@pytest.mark.parametrize(
    ("factory", "expected"),
    [
        (samples.low_contrast_window, "contrast"),
        (samples.dark_only_failure_window, "contrast"),
        (samples.clipped_window, "clipping"),
        (samples.clipped_placeholder_window, "clipping"),
        (samples.tiny_target_window, "target-size"),
        (samples.unnamed_icon_button_window, "accessible-name"),
        (samples.no_tab_focus_window, "keyboard"),
    ],
)
def test_each_broken_sample_is_caught_by_the_matching_check(
    factory: Callable[[Scenario], QWidget], expected: str
) -> None:
    assert expected in _kinds(_errors(factory))


def test_a_hard_coded_colour_only_fails_in_the_themes_it_does_not_suit() -> None:
    findings = _errors(samples.dark_only_failure_window)
    scenarios = {f.scenario.split("-")[1] for f in findings}
    assert "dark" in scenarios
    assert "light" not in scenarios


def test_a_widget_that_looks_identical_when_focused_is_reported() -> None:
    findings = run_matrix(samples.no_focus_indicator_window, themes=("light",), texts=("en",))
    assert ("focus-visible", "error") in {(f.check, f.severity) for f in findings}


def test_the_reference_window_has_a_visible_focus_indicator_or_says_it_could_not_check() -> None:
    findings = [
        f
        for f in run_matrix(samples.good_window, themes=("light",), texts=("en",))
        if f.check == "focus-visible"
    ]
    assert all(f.severity == "warn" for f in findings)


def test_findings_name_the_scenario_and_widget() -> None:
    finding = _errors(samples.clipped_window)[0]
    assert finding.scenario.startswith("x1-")
    assert finding.widget == "clipped"


@pytest.mark.safety
def test_inv11_overlay_flags_are_all_required() -> None:
    overlay = QWidget()
    overlay.setWindowFlags(
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowTransparentForInput
    )
    overlay.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    overlay.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    assert check_passive_overlay_flags(overlay) == []

    ordinary = QWidget()
    missing = {f.message for f in check_passive_overlay_flags(ordinary)}
    assert any("WindowTransparentForInput" in m for m in missing)
    assert any("WA_ShowWithoutActivating" in m for m in missing)
    assert any("Tool window" in m for m in missing)


@pytest.mark.safety
def test_inv3_inv11_interactive_chrome_is_non_activating_but_never_click_through() -> None:
    chrome = QWidget()
    chrome.setWindowFlags(
        Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
    )
    chrome.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert check_interactive_chrome_flags(chrome) == []

    # Click-through chrome would make Stop and Confirm unclickable, so it must be reported.
    chrome.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    assert any("accept clicks" in f.message for f in check_interactive_chrome_flags(chrome))


def test_the_two_window_classes_disagree_on_click_through_on_purpose() -> None:
    chrome = QWidget()
    chrome.setWindowFlags(
        Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
    )
    chrome.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert check_passive_overlay_flags(chrome) != []
    assert check_interactive_chrome_flags(chrome) == []


def test_cli_runs_each_scale_in_its_own_process_and_writes_a_gallery(tmp_path: Path) -> None:
    repo_host = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(repo_host), "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run(  # noqa: S603
        [
            sys.executable, "-m", "updraft_host.ui.qa.matrix", "run",
            "updraft_host.ui.qa.samples:good_window", "--out", str(tmp_path), "--scales", "1,2",
        ],
        env=env, capture_output=True, text=True, check=False, cwd=repo_host,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "gallery.html").exists()
    assert json.loads((tmp_path / "findings.json").read_text(encoding="utf-8")) is not None
    from PySide6.QtGui import QImage

    one, two = QImage(str(tmp_path / "x1-light-en.png")), QImage(str(tmp_path / "x2-light-en.png"))
    assert two.width() > one.width() * 1.5, "scale 2 must really render at a larger pixel size"


def test_cli_exits_1_when_a_check_fails(tmp_path: Path) -> None:
    repo_host = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(repo_host), "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run(  # noqa: S603
        [
            sys.executable, "-m", "updraft_host.ui.qa.matrix", "run",
            "updraft_host.ui.qa.samples:clipped_window", "--out", str(tmp_path), "--scales", "1",
        ],
        env=env, capture_output=True, text=True, check=False, cwd=repo_host,
    )  # fmt: skip
    assert done.returncode == 1
    assert "clipping" in done.stdout
