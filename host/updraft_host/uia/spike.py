"""UI Automation coverage spike: what share of benchmark targets can be found by name?

Phase 1 gate: UIA resolves >= 60% of Updraft-30 targets by name. This spike reads the UIA tree of ONE named
window, matches element names against a list of target labels, and prints counts plus the unresolved target
labels (which come from the target list, never from the screen).

INV-8: `IsPassword` is checked before anything else about an element is read; password fields are never
matched and their names are never read. No Value or Text pattern is ever touched.

    uv run python -m updraft_host.uia.spike --fixture
    uv run python -m updraft_host.uia.spike --window "Untitled - Notepad" --target Save --target Open
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

GATE_COVERAGE = 0.60


@dataclass(frozen=True)
class UiaElement:
    name: str  # empty for password fields: their name is never read
    automation_id: str
    control_type: str
    is_password: bool


@dataclass(frozen=True)
class Target:
    label: str
    automation_id: str | None = None


@dataclass(frozen=True)
class CoverageReport:
    targets: int
    elements_seen: int
    resolved_by_name: int
    resolved_by_id: int
    coverage_by_name: float
    unresolved: tuple[str, ...]
    skipped_password_fields: int
    verdict: str


def walk_tree(root: Any, max_depth: int) -> list[UiaElement]:
    """Depth-first walk below `root` (not including it). `root` needs GetChildren(); each child needs
    IsPassword, Name, AutomationId and ControlTypeName, read in that order."""
    found: list[UiaElement] = []

    def visit(control: Any, depth: int) -> None:
        if depth > max_depth:
            return
        for child in control.GetChildren():
            is_password = bool(child.IsPassword)
            name = "" if is_password else str(child.Name)
            found.append(UiaElement(name, str(child.AutomationId), str(child.ControlTypeName), is_password))
            visit(child, depth + 1)

    visit(root, 1)
    return found


def _norm(text: str) -> str:
    return text.strip().casefold()


def coverage(targets: list[Target], elements: list[UiaElement]) -> CoverageReport:
    usable = [e for e in elements if not e.is_password]
    names = {_norm(e.name) for e in usable if e.name.strip()}
    ids = {e.automation_id for e in usable if e.automation_id}
    by_name = [t for t in targets if _norm(t.label) in names]
    # Qt reports AutomationId as a dotted path ("QApplication.window.QWidget.btnSave"), so accept a suffix.
    by_id = [
        t
        for t in targets
        if t.automation_id and any(i == t.automation_id or i.endswith("." + t.automation_id) for i in ids)
    ]
    ratio = len(by_name) / len(targets) if targets else 0.0
    verdict = "NO_TARGETS" if not targets else ("PASS" if ratio >= GATE_COVERAGE else "FAIL")
    resolved = {t.label for t in by_name}
    return CoverageReport(
        targets=len(targets),
        elements_seen=len(elements),
        resolved_by_name=len(by_name),
        resolved_by_id=len(by_id),
        coverage_by_name=ratio,
        unresolved=tuple(t.label for t in targets if t.label not in resolved),
        skipped_password_fields=len(elements) - len(usable),
        verdict=verdict,
    )


def snapshot_window(window_title: str, max_depth: int) -> list[UiaElement]:
    import uiautomation as auto  # Windows-only, imported lazily so tests run anywhere

    with auto.UIAutomationInitializerInThread():
        window = auto.WindowControl(searchDepth=1, Name=window_title)
        if not window.Exists(maxSearchSeconds=5, searchIntervalSeconds=0.5):
            raise LookupError("window not found")
        return walk_tree(window, max_depth)


def _fixture_targets() -> list[Target]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from fixture.app import CONTROLS

    return [Target(c.label, c.name) for c in CONTROLS if c.name != "txtPassword"]


def main(
    argv: list[str] | None = None,
    *,
    snapshot_fn: Callable[[str, int], list[UiaElement]] = snapshot_window,
) -> int:
    parser = argparse.ArgumentParser(description="UIA coverage spike for one window.")
    parser.add_argument("--window", default="Updraft Fixture", help="exact window title")
    parser.add_argument("--fixture", action="store_true", help="targets = the fixture app manifest")
    parser.add_argument("--target", action="append", default=[], help="a target label; repeatable")
    parser.add_argument("--max-depth", type=int, default=8)
    parser.add_argument("--min-coverage", type=float, default=None, help="exit 3 if coverage is below this")
    args = parser.parse_args(argv)

    targets = _fixture_targets() if args.fixture else [Target(label) for label in args.target]
    if not targets:
        print("Give --fixture or at least one --target.", file=sys.stderr)
        return 2
    try:
        elements = snapshot_fn(args.window, args.max_depth)
    except (LookupError, OSError) as exc:
        print(json.dumps({"event": "error", "type": type(exc).__name__}))
        return 1
    report = coverage(targets, elements)
    print(json.dumps({"event": "uia_coverage", **asdict(report)}))
    if args.min_coverage is not None and report.coverage_by_name < args.min_coverage:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
