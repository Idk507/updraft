"""Render matrix: build a widget under every theme x text x DPI-scale combination, check it, save PNGs.

    uv run python -m updraft_host.ui.qa.matrix run updraft_host.ui.command_bar:build --out bench/runs/ui

`build(scenario) -> QWidget` must create the widget fresh and take every user-visible string through
`scenario.t("Default text")`, so long, CJK and right-to-left text can be substituted. DPI scale is applied
with QT_SCALE_FACTOR, which must be set before Qt starts, so each scale runs in its own subprocess.
Exit code 1 when any error-level finding exists. Development tooling only.
"""

from __future__ import annotations

import argparse
import html
import importlib
import json
import os
import subprocess
import sys
import zlib
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from updraft_host.ui.qa.checks import Finding, Thresholds, check_tree

THEMES = ("light", "dark", "high_contrast")
TEXTS = ("en", "long", "cjk", "rtl")
SCALES = (1.0, 1.25, 1.5, 2.0)

_CJK = ("设置与偏好选项", "保存更改", "发送消息", "日本語の設定を開く", "취소하고 닫기")
_RTL = ("الإعدادات والتفضيلات", "حفظ التغييرات", "إرسال الرسالة", "إيقاف المساعد")


@dataclass(frozen=True)
class Scenario:
    scale: float
    theme: str
    text: str

    @property
    def name(self) -> str:
        return f"x{self.scale:g}-{self.theme}-{self.text}"

    def t(self, default: str) -> str:
        """Substitute a user-visible string for this scenario's text set."""
        pick = zlib.crc32(default.encode())
        if self.text == "long":
            return f"{default} with a much longer description than anyone planned for"
        if self.text == "cjk":
            return _CJK[pick % len(_CJK)]
        if self.text == "rtl":
            return _RTL[pick % len(_RTL)]
        return default


Factory = Callable[[Scenario], QWidget]

_COLOURS = {
    "light": dict(
        window="#f3f3f3", text="#1a1a1a", base="#ffffff", button="#e6e6e6", hl="#0067c0", hl_text="#ffffff"
    ),
    "dark": dict(
        window="#202020", text="#f2f2f2", base="#2b2b2b", button="#333333", hl="#4cc2ff", hl_text="#000000"
    ),
    "high_contrast": dict(
        window="#000000", text="#ffffff", base="#000000", button="#000000", hl="#ffff00", hl_text="#000000"
    ),
}


def make_palette(theme: str) -> QPalette:
    c = _COLOURS[theme]
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: c["window"],
        QPalette.ColorRole.WindowText: c["text"],
        QPalette.ColorRole.Base: c["base"],
        QPalette.ColorRole.AlternateBase: c["window"],
        QPalette.ColorRole.Text: c["text"],
        QPalette.ColorRole.Button: c["button"],
        QPalette.ColorRole.ButtonText: c["text"],
        QPalette.ColorRole.Highlight: c["hl"],
        QPalette.ColorRole.HighlightedText: c["hl_text"],
        QPalette.ColorRole.ToolTipBase: c["base"],
        QPalette.ColorRole.ToolTipText: c["text"],
    }
    for role, value in roles.items():
        p.setColor(role, QColor(value))
    placeholder = QColor(c["text"])
    placeholder.setAlphaF(0.75 if theme != "high_contrast" else 1.0)
    p.setColor(QPalette.ColorRole.PlaceholderText, placeholder)
    return p


_FONT_FILES = ("segoeui.ttf", "segoeuib.ttf", "arial.ttf", "msyh.ttc", "malgun.ttf", "YuGothR.ttc")
_FALLBACK_DIRS = ("/usr/share/fonts", "/Library/Fonts", "/System/Library/Fonts")


def ensure_fonts() -> int:
    """Make sure Qt can draw real glyphs. The `offscreen` platform ships with NO fonts and silently renders
    every character as an empty box, which would make every contrast and clipping check meaningless.
    Returns the number of font families available; raises if there are none."""
    if not QFontDatabase.families():
        windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for name in _FONT_FILES:
            if (windir / name).exists():
                QFontDatabase.addApplicationFont(str(windir / name))
        if not QFontDatabase.families():
            for root in _FALLBACK_DIRS:
                for path in list(Path(root).rglob("*.ttf"))[:20]:
                    QFontDatabase.addApplicationFont(str(path))
    families = QFontDatabase.families()
    if not families:
        msg = "No fonts available to Qt: text would render as boxes and the UI checks would prove nothing."
        raise RuntimeError(msg)
    for preferred in ("Segoe UI", "Arial", families[0]):
        if preferred in families:
            QApplication.setFont(QFont(preferred, 10))
            break
    return len(families)


def current_scale() -> float:
    return float(os.environ.get("QT_SCALE_FACTOR", "1"))


def run_matrix(
    factory: Factory,
    *,
    themes: tuple[str, ...] = THEMES,
    texts: tuple[str, ...] = TEXTS,
    out_dir: Path | None = None,
    thresholds: Thresholds | None = None,
    focus: bool = True,
) -> list[Finding]:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    app.setStyle("Fusion")
    ensure_fonts()
    th = thresholds or Thresholds()
    findings: list[Finding] = []
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    for theme in themes:
        for text in texts:
            scenario = Scenario(current_scale(), theme, text)
            app.setPalette(make_palette(theme))
            app.setLayoutDirection(
                Qt.LayoutDirection.RightToLeft if text == "rtl" else Qt.LayoutDirection.LeftToRight
            )
            widget = factory(scenario)
            widget.show()
            widget.adjustSize()
            app.processEvents()
            scenario_th = th
            if theme == "high_contrast":
                scenario_th = Thresholds(7.0, 4.5, th.min_target_px, th.warn_target_px)
            findings += check_tree(widget, scenario.name, scenario_th, focus=focus)
            if out_dir is not None:
                widget.grab().save(str(out_dir / f"{scenario.name}.png"))
            widget.close()
            widget.deleteLater()
            app.processEvents()
    return findings


def _load_factory(target: str) -> Factory:
    module_name, _, func = target.partition(":")
    sys.path.insert(0, os.getcwd())
    factory: Factory = getattr(importlib.import_module(module_name), func)
    return factory


def _gallery(out_dir: Path, findings: list[Finding], scenarios: list[str]) -> None:
    rows = []
    for name in scenarios:
        mine = [f for f in findings if f.scenario == name]
        items = "".join(
            f"<li class={f.severity}>"
            f"{html.escape(f.check)}: {html.escape(f.widget)} - {html.escape(f.message)}</li>"
            for f in mine
        )
        title = html.escape(name)
        rows.append(
            f"<section><h3>{title} ({len(mine)})</h3><img src='{title}.png'><ul>{items}</ul></section>"
        )
    style = (
        "body{font:14px sans-serif;margin:16px}"
        "section{display:inline-block;vertical-align:top;margin:8px;max-width:520px}"
        ".error{color:#b00020}.warn{color:#8a6d00}img{max-width:100%;border:1px solid #888}"
    )
    (out_dir / "gallery.html").write_text(
        f"<!doctype html><meta charset=utf-8><style>{style}</style>{''.join(rows)}", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UI render matrix")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("run", "worker"):
        p = sub.add_parser(name)
        p.add_argument("target", help="module:function returning a widget factory")
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--no-focus-check", action="store_true")
    sub.choices["run"].add_argument("--scales", default=",".join(f"{s:g}" for s in SCALES))
    args = parser.parse_args(argv)

    if args.cmd == "worker":
        found = run_matrix(_load_factory(args.target), out_dir=args.out, focus=not args.no_focus_check)
        print(json.dumps([asdict(f) for f in found]))
        return 0

    all_findings: list[Finding] = []
    names: list[str] = []
    for scale in (float(s) for s in args.scales.split(",")):
        env = {
            **os.environ,
            "QT_SCALE_FACTOR": f"{scale:g}",
            "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen"),
        }
        cmd = [
            sys.executable,
            "-m",
            "updraft_host.ui.qa.matrix",
            "worker",
            args.target,
            "--out",
            str(args.out),
        ]
        if args.no_focus_check:
            cmd.append("--no-focus-check")
        done = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode != 0:
            print(f"scale {scale:g} failed:\n{done.stderr[-2000:]}", file=sys.stderr)
            return 2
        all_findings += [Finding(**item) for item in json.loads(done.stdout.strip().splitlines()[-1])]
        names += [f"x{scale:g}-{t}-{x}" for t in THEMES for x in TEXTS]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "findings.json").write_text(
        json.dumps([asdict(f) for f in all_findings], indent=1), encoding="utf-8"
    )
    _gallery(args.out, all_findings, names)
    errors = [f for f in all_findings if f.severity == "error"]
    warnings = len(all_findings) - len(errors)
    gallery = args.out / "gallery.html"
    print(f"{len(names)} scenarios, {len(errors)} errors, {warnings} warnings; gallery: {gallery}")
    for f in errors[:25]:
        print(f"  [{f.scenario}] {f.check}: {f.widget} - {f.message}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
