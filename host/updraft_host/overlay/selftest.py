"""Self-test for the overlay layer. Run it with the real Windows Qt platform:

    set QT_QPA_PLATFORM=windows
    python -m updraft_host.overlay.selftest            # windows kept off-screen, no flash
    python -m updraft_host.overlay.selftest --capture  # also flashes three small squares for ~3 s

``--capture`` is the INV-11 proof (threat model T10). It shows a MAGENTA passive overlay and a YELLOW
interactive window (both capture-excluded) and a CYAN control window (a normal window, NOT excluded), captures
the primary monitor with the same library the agent uses, and counts pixels of each colour INSIDE each
window's own rectangle. It passes only if cyan IS seen and magenta and yellow are NOT. Then it switches the
exclusion off and requires magenta and yellow to appear (negative control), so "nothing seen" cannot be a
blind
detector. Frames stay in memory, are only counted, and are never saved or sent anywhere.

Do not run ``--capture`` while an agent session is active: the negative control briefly makes two squares
visible to capture.

Prints one JSON line. Exit code 0 = pass, 1 = fail.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from typing import Any, cast

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from updraft_host.overlay import winapi
from updraft_host.overlay.window import (
    ProcessWindowAudit,
    WindowClass,
    attach,
    find_unexcluded_windows,
    verify,
)

MAGENTA = (255, 0, 255)
YELLOW = (255, 255, 0)
CYAN = (0, 255, 255)
SIZE = 160


class _Block(QWidget):
    def __init__(self, rgb: tuple[int, int, int]) -> None:
        super().__init__()
        self._color = QColor(*rgb)
        self.resize(SIZE, SIZE)

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._color)
        painter.end()


def _pump(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def static_checks(app: QApplication) -> dict[str, Any]:
    """Create each class and read the real Win32 state back. Anything shown is moved far off-screen first."""
    out: dict[str, Any] = {}
    reasons: list[str] = []
    for cls in WindowClass:
        widget = _Block(MAGENTA)
        guard = attach(widget, cls, on_blocked=reasons.append)
        hwnd = int(guard.widget.winId())
        out[cls.value] = {"problems": verify(widget, cls), "ex_style": hex(winapi.get_ex_style(hwnd))}
        widget.deleteLater()

    # Repair: strip the exclusion behind the guard's back; reverify must put it back.
    widget = _Block(MAGENTA)
    guard = attach(widget, WindowClass.PASSIVE, on_blocked=reasons.append)
    hwnd = int(widget.winId())
    winapi._lib().SetWindowDisplayAffinity(hwnd, winapi.WDA_NONE)
    before = winapi.get_display_affinity(hwnd)
    guard.reverify()
    out["repair"] = {"affinity_before": before, "affinity_after": winapi.get_display_affinity(hwnd)}
    widget.deleteLater()

    # Bypass: exclusion lost AND repair impossible, then a DIRECT widget.show() (not guard.show()).
    # The window must end up not visible, and the host callback must have been told.
    told: list[str] = []
    widget = _Block(MAGENTA)
    attach(widget, WindowClass.INTERACTIVE, on_blocked=told.append)
    hwnd = int(widget.winId())
    real_exclude = winapi.exclude_from_capture

    def broken(_hwnd: int) -> None:
        raise winapi.OverlayError("simulated: exclusion unavailable")

    winapi._lib().SetWindowDisplayAffinity(hwnd, winapi.WDA_NONE)
    winapi.exclude_from_capture = broken  # type: ignore[assignment]
    try:
        widget.move(-3000, -3000)  # off-screen even if it did appear
        widget.show()
        _pump(app, 0.4)
        visible = winapi.is_window_visible(hwnd)
    finally:
        winapi.exclude_from_capture = real_exclude
    out["bypass"] = {"visible_after": visible, "host_told": bool(told), "qt_visible": widget.isVisible()}
    widget.deleteLater()

    # Process audit: a plain top-level window that never went through attach() (think tooltip or menu) is
    # excluded from capture as soon as it is shown.
    audit = ProcessWindowAudit(app, reasons.append)
    plain = _Block(CYAN)
    plain.move(-3000, -3000)
    plain.show()
    _pump(app, 0.3)
    out["audit"] = {
        "new_toplevel_excluded": winapi.is_excluded_from_capture(int(plain.winId())),
        "count": audit.excluded_count,
    }
    plain.hide()
    plain.deleteLater()
    # And when exclusion is impossible, the popup must not stay visible at the Win32 level.
    stuck = _Block(CYAN)
    stuck.move(-3000, -3000)
    stuck_told: list[str] = []
    audit._on_blocked = stuck_told.append
    winapi.exclude_from_capture = broken  # type: ignore[assignment]
    try:
        stuck.show()
        _pump(app, 0.4)
        stuck_visible = winapi.is_window_visible(int(stuck.winId()))
    finally:
        winapi.exclude_from_capture = real_exclude
    out["audit"]["fail_closed"] = stuck_visible is False and bool(stuck_told)
    stuck.deleteLater()
    app.removeEventFilter(audit)

    # Focus: only when the host says no agent action can run, and it revokes itself on hide.
    bar = _Block(MAGENTA)
    idle = {"value": False}
    guard = attach(
        bar, WindowClass.INTERACTIVE, on_blocked=reasons.append, can_take_focus=lambda: idle["value"]
    )
    refused = False
    try:
        guard.allow_activation(True)
    except winapi.OverlayError:
        refused = True
    idle["value"] = True
    guard.allow_activation(True)
    allowed_style = winapi.get_ex_style(int(bar.winId()))
    bar.move(-3000, -3000)
    bar.show()
    _pump(app, 0.2)
    bar.hide()
    _pump(app, 0.2)
    out["focus"] = {
        "refused_while_agent_may_act": refused,
        "noactivate_cleared_when_allowed": not allowed_style & winapi.WS_EX_NOACTIVATE,
        "revoked_on_hide": not guard.activation_allowed
        and bool(winapi.get_ex_style(int(bar.winId())) & winapi.WS_EX_NOACTIVATE),
    }
    bar.deleteLater()
    return out


def _count(frame: Any, rgb: tuple[int, int, int], rect: tuple[int, int, int, int], tol: int = 12) -> int:
    import numpy as np

    x0, y0, x1, y1 = rect
    region = frame.frame_buffer[max(y0, 0) : y1, max(x0, 0) : x1]  # BGRA
    target = np.array([rgb[2], rgb[1], rgb[0]], dtype=np.int16)
    close = np.abs(region[:, :, :3].astype(np.int16) - target).max(axis=2) <= tol
    return int(close.sum())


def _physical_rect(widget: QWidget, screen: Any) -> tuple[int, int, int, int]:
    dpr = screen.devicePixelRatio()
    geo = screen.geometry()
    g = widget.frameGeometry()
    pad = 4
    return (
        int((g.x() - geo.x()) * dpr) - pad,
        int((g.y() - geo.y()) * dpr) - pad,
        int((g.x() + g.width() - geo.x()) * dpr) + pad,
        int((g.y() + g.height() - geo.y()) * dpr) + pad,
    )


def capture_check(app: QApplication) -> dict[str, Any]:
    from windows_capture import WindowsCapture

    screen = QGuiApplication.primaryScreen()
    geo = screen.geometry()
    passive, interactive, control = _Block(MAGENTA), _Block(YELLOW), _Block(CYAN)
    control.setWindowFlags(
        Qt.WindowType.Tool
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    control.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    reasons: list[str] = []
    guards = [
        attach(passive, WindowClass.PASSIVE, on_blocked=reasons.append),
        attach(interactive, WindowClass.INTERACTIVE, on_blocked=reasons.append),
    ]
    for i, widget in enumerate((passive, interactive, control)):
        widget.setGeometry(QRect(geo.x() + 60 + i * (SIZE + 40), geo.y() + 60, SIZE, SIZE))
    for guard in guards:
        guard.show()
    control.show()
    _pump(app, 0.6)
    rects = {
        "magenta": _physical_rect(passive, screen),
        "yellow": _physical_rect(interactive, screen),
        "cyan": _physical_rect(control, screen),
    }
    colours = {"magenta": MAGENTA, "yellow": YELLOW, "cyan": CYAN}
    area = (SIZE * screen.devicePixelRatio()) ** 2

    def grab() -> dict[str, int]:
        seen = {"magenta": 0, "yellow": 0, "cyan": 0, "frames": 0}
        done = threading.Event()
        capture = WindowsCapture(cursor_capture=False, minimum_update_interval=50)

        def on_frame_arrived(frame: Any, ctl: Any) -> None:
            seen["frames"] += 1
            for name, rgb in colours.items():
                seen[name] = max(seen[name], _count(frame, rgb, rects[name]))
            if seen["frames"] >= 15:
                done.set()
                ctl.stop()

        def on_closed() -> None:
            done.set()

        capture.event(on_frame_arrived)
        capture.event(on_closed)
        handle = capture.start_free_threaded()
        started = time.monotonic()
        while not done.is_set() and time.monotonic() - started < 6:
            _pump(app, 0.05)
        handle.stop()
        handle.wait()
        return seen

    excluded = grab()
    # What the process's own audit says while all three windows are up: only the cyan control may be listed.
    audit = find_unexcluded_windows()
    affinities = {
        "passive": hex(winapi.get_display_affinity(int(passive.winId()))),
        "interactive": hex(winapi.get_display_affinity(int(interactive.winId()))),
    }
    # Negative control: switch the exclusion OFF on the same windows and capture again. Both colours must now
    # show up, otherwise "zero" above could just mean the detector or the window position is broken.
    for guard in guards:
        guard.stop_watchdog()  # otherwise the guard would (correctly) repair the exclusion mid-measurement
    for window in (passive, interactive):
        winapi._lib().SetWindowDisplayAffinity(int(window.winId()), winapi.WDA_NONE)
    _pump(app, 0.3)
    not_excluded = grab()
    for widget in (passive, interactive, control):
        widget.hide()
    solid = 0.9 * area
    result: dict[str, Any] = {
        "excluded": excluded,
        "affinities": affinities,
        "audit_unexcluded": audit,
        "control_not_excluded": not_excluded,
        "blocked_reasons": reasons,
    }
    result["pass"] = (
        excluded["frames"] > 0
        and excluded["cyan"] >= solid
        and excluded["magenta"] <= 5
        and excluded["yellow"] <= 5
        and not_excluded["magenta"] >= solid
        and not_excluded["yellow"] >= solid
        and len(audit) == 1  # only the cyan control
        and not reasons
    )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--capture", action="store_true", help="flash squares, prove exclusion")
    args = parser.parse_args(argv)
    app = cast("QApplication", QApplication.instance() or QApplication(sys.argv[:1]))
    result: dict[str, Any] = {"platform": app.platformName(), "windows_build": winapi.windows_build()}
    try:
        static = static_checks(app)
        result["static"] = static
        ok = (
            not static["passive"]["problems"]
            and not static["interactive"]["problems"]
            and static["repair"]["affinity_after"] == winapi.WDA_EXCLUDEFROMCAPTURE
            and static["bypass"]["visible_after"] is False
            and static["bypass"]["host_told"]
            and all(static["focus"].values())
            and static["audit"]["new_toplevel_excluded"]
            and static["audit"]["fail_closed"]
        )
        if args.capture:
            result["capture"] = capture_check(app)
            ok = ok and result["capture"]["pass"]
    except winapi.OverlayError as exc:
        result["error"] = type(exc).__name__ + ": " + str(exc)
        ok = False
    result["pass"] = ok
    print(json.dumps(result))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
