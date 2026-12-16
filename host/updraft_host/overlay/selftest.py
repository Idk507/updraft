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


def _centre(hwnd: int) -> tuple[int, int]:
    """Centre of a window in physical screen pixels (what the executor aims at)."""
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2


def shell_checks(app: QApplication) -> dict[str, Any]:
    """The real bar and review pill, built through the shell, on real windows (moved far off-screen so
    nothing flashes). Checks what the executor's gate would see: the bar is not in the way of nothing, an
    agent click on it is refused, showing it does not take the foreground, and Stop/Confirm behave."""
    import ctypes
    import os
    from ctypes import wintypes

    from updraft_host.input.gate import DispatchGate, DispatchRefused
    from updraft_host.shell import Activity, OverlayShell

    real_place = OverlayShell._place

    def place(self: OverlayShell, widget: QWidget, *, top: int) -> None:
        if widget is self.bar:
            real_place(self, widget, top=top)  # the bar is placed for real: Stop must be reachable
        else:
            widget.adjustSize()
            widget.move(-3000, -2900)  # the pill stays off-screen so only the bar is ever seen

    OverlayShell._place = place  # type: ignore[method-assign]
    told: list[str] = []
    pauses: list[int] = []
    confirmed: list[str] = []
    cancelled: list[tuple[str, str]] = []

    def set_pause() -> bool:
        pauses.append(1)
        return True

    shell = OverlayShell(app, on_blocked=told.append, set_pause=set_pause)
    shell.review_confirmed.connect(confirmed.append)
    shell.review_cancelled.connect(lambda a, r: cancelled.append((a, r)))
    out: dict[str, Any] = {}
    gate = DispatchGate(shell.overlay_can_take_focus, lambda: True, pause_state=lambda: False)

    def refusal_key(g: DispatchGate) -> str | None:
        g.agent_may_act = shell.agent_may_act
        try:
            g.check("key")
        except DispatchRefused as exc:
            return exc.code
        return None

    def refusal(point: tuple[int, int]) -> str | None:
        try:
            gate.check("pointer", point)
        except DispatchRefused as exc:
            return exc.code
        return None

    shell.show_bar()
    _pump(app, 0.3)
    bar_hwnd = int(shell.bar.winId())
    out["bar"] = {
        "problems": verify(shell.bar, WindowClass.INTERACTIVE),
        "visible": winapi.is_window_visible(bar_hwnd),
        "not_foreground": winapi.foreground_window_pid() != os.getpid(),
        "agent_click_refused": refusal(_centre(bar_hwnd)),
    }

    # A click-through overlay drawn over a control must not stop the executor clicking that control.
    passive = _Block(MAGENTA)
    passive_guard = attach(passive, WindowClass.PASSIVE, on_blocked=told.append)
    passive.move(-3000, -2600)  # off-screen BEFORE it is shown
    passive_guard.show()
    _pump(app, 0.3)
    passive_hwnd = int(passive.winId())
    # The OS hit test skips click-through windows: nothing is reported at the overlay's own centre (there is
    # no other window at this off-screen spot), and the gate says "no window", never "own window".
    out["passive"] = {
        "hit": winapi.window_at_point(*_centre(passive_hwnd)),
        "refusal": refusal(_centre(passive_hwnd)),
    }
    passive.hide()

    shell.start_session()
    shell.request_review("Send the email to Priya", "r1", 5)
    _pump(app, 0.3)
    pill = shell._pill
    assert pill is not None
    pill_hwnd = int(pill.winId())
    out["pill"] = {
        "problems": verify(pill, WindowClass.INTERACTIVE),
        "visible": winapi.is_window_visible(pill_hwnd),
        "agent_click_refused": refusal(_centre(pill_hwnd)),
        "audit_unexcluded": find_unexcluded_windows(),
    }
    pill._arm_delay_s = 0.0
    pill.confirm.click()
    _pump(app, 0.3)
    out["confirm"] = {
        "confirmed": list(confirmed),
        "cancelled": list(cancelled),
        "pill_hidden": not winapi.is_window_visible(pill_hwnd),
        "running_again": shell.activity is Activity.RUNNING,
        "focus_open": shell.overlay_can_take_focus(),
    }
    shell.bar.stop.click()
    out["stop"] = {"pause_signals": len(pauses), "paused": shell.activity is Activity.PAUSED}
    out["blocked_reasons"] = list(told)

    # The Stop button cannot be removed or made unusable while the agent can act. WM_CLOSE is ignored; every
    # other way of making it unclickable (hidden or moved or shrunk or disabled or clipped or faint or
    # minimised or covered, all done to the real window the way another process could) pauses the session,
    # and the shell recovers afterwards.
    shell.start_session()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW(wintypes.HWND(bar_hwnd), 0x0010, 0, 0)  # WM_CLOSE
    _pump(app, 0.3)
    survived_close = winapi.is_window_visible(bar_hwnd) and shell.activity is Activity.RUNNING
    out["stop_button"] = {
        "survived_wm_close": survived_close,
        "reachable_at_start": shell.stop_problems() == [],
    }
    out["attacks"] = _stop_attacks(app, shell, bar_hwnd, pauses)
    out["stop_button"]["gate_refuses"] = None
    gate.agent_may_act = shell.agent_may_act
    shell.start_session()
    shell._set_state(Activity.PAUSED)
    out["stop_button"]["gate_refuses"] = refusal_key(gate)
    shell.close()
    return out


def _stop_attacks(app: QApplication, shell: Any, hwnd: int, pauses: list[int]) -> dict[str, Any]:
    import ctypes
    from ctypes import wintypes

    from updraft_host.shell import Activity

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    h = wintypes.HWND(hwnd)
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]  # fmt: skip
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_ubyte,
        wintypes.DWORD,
    ]
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    left, top, right, bottom = winapi.window_rect(hwnd)
    flags = 0x0004 | 0x0010  # SWP_NOZORDER | SWP_NOACTIVATE
    covers: list[QWidget] = []

    def move_to(x: int, y: int, w: int, hgt: int) -> None:
        user32.SetWindowPos(h, None, x, y, w, hgt, flags)

    def hide() -> None:
        user32.ShowWindow(h, 0)

    def unhide() -> None:
        user32.ShowWindow(h, 5)  # SW_SHOW

    def cover_area(area: tuple[int, int, int, int], *, click_through: bool = False) -> None:
        block = _Block(CYAN)
        flags_ = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if click_through:
            flags_ |= Qt.WindowType.WindowTransparentForInput  # opaque, but the mouse goes through it
        block.setWindowFlags(flags_)
        block.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        scale = shell.bar.devicePixelRatioF()
        x0, y0, x1, y1 = area
        block.setGeometry(
            round(x0 / scale), round(y0 / scale), round((x1 - x0) / scale), round((y1 - y0) / scale)
        )
        block.show()
        covers.append(block)
        _pump(app, 0.2)

    def cover() -> None:
        cover_area((left, top, right, bottom))

    def cover_click_through() -> None:
        cover_area((left, top, right, bottom), click_through=True)

    def cover_partly() -> None:
        """Everything of the Stop button except a gap around its centre, so a single centre probe passes."""
        sx0, sy0, sx1, sy1 = stop_rect()
        cx = (sx0 + sx1) // 2
        cover_area((sx0, sy0, cx - 3, sy1))
        cover_area((cx + 3, sy0, sx1, sy1))

    def uncover() -> None:
        for block in covers:
            block.hide()
            block.deleteLater()
        covers.clear()

    def faint() -> None:
        winapi.set_ex_style_bits(hwnd, add=winapi.WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(h, 0, 0, 0x2)

    def unfaint() -> None:
        user32.SetLayeredWindowAttributes(h, 0, 255, 0x2)
        winapi.set_ex_style_bits(hwnd, remove=winapi.WS_EX_LAYERED)

    full = (right - left, bottom - top)
    scale = shell.bar.devicePixelRatioF()

    def stop_rect() -> tuple[int, int, int, int]:
        box = shell.bar.stop.geometry()
        return (
            left + round(box.left() * scale),
            top + round(box.top() * scale),
            left + round((box.right() + 1) * scale),
            top + round((box.bottom() + 1) * scale),
        )

    def stop_off_screen() -> None:
        """Slide the bar so part of it is still on screen but the Stop button's centre is past the edge."""
        screen = QGuiApplication.primaryScreen().geometry()
        edge = round((screen.x() + screen.width()) * scale)
        sx0, _sy0, sx1, _sy1 = stop_rect()
        centre_offset = (sx0 + sx1) // 2 - left
        move_to(edge - centre_offset + 20, top, *full)

    def key_stop_see_through() -> None:
        winapi.set_ex_style_bits(hwnd, add=winapi.WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(
            h, 0x0000FF00, 255, 0x1
        )  # LWA_COLORKEY, a colour the bar never draws

    def key_stop_solid() -> None:
        user32.SetLayeredWindowAttributes(h, 0, 255, 0x2)
        winapi.set_ex_style_bits(hwnd, remove=winapi.WS_EX_LAYERED)

    def off_screen() -> None:
        move_to(-32000, -32000, *full)

    def back() -> None:
        move_to(left, top, *full)

    def shrink() -> None:
        move_to(left, top, 0, 0)

    def clip() -> None:
        user32.SetWindowRgn(h, gdi32.CreateRectRgn(0, 0, 0, 0), True)

    def unclip() -> None:
        user32.SetWindowRgn(h, None, True)

    attacks: dict[str, tuple[Any, Any]] = {
        "hidden_from_outside": (hide, unhide),
        "moved_off_screen": (off_screen, back),
        "shrunk_to_nothing": (shrink, back),
        "disabled": (lambda: user32.EnableWindow(h, False), lambda: user32.EnableWindow(h, True)),
        "clipped_to_nothing": (clip, unclip),
        "made_invisible": (faint, unfaint),
        "minimised": (lambda: user32.ShowWindow(h, 6), lambda: user32.ShowWindow(h, 9)),
        "covered_by_another_window": (cover, uncover),
        "covered_by_a_click_through_window": (cover_click_through, uncover),
        "partly_covered_with_a_gap_at_the_centre": (cover_partly, uncover),
        "stop_button_pushed_off_the_screen_edge": (stop_off_screen, back),
        "colour_key_makes_it_see_through": (key_stop_see_through, key_stop_solid),
    }
    results: dict[str, Any] = {}
    for name, (do, undo) in attacks.items():
        shell.start_session()
        before = len(pauses)
        do()
        _pump(app, 0.15)
        shell._check_bar_visible()
        paused = shell.activity is Activity.PAUSED and len(pauses) > before
        undo()
        _pump(app, 0.15)
        try:
            shell.recover()
            shell.start_session()
            recovered = shell.activity is Activity.RUNNING
        except Exception as exc:  # report, do not crash the whole run
            recovered = False
            results[name + "_recover_error"] = str(exc)
        results[name] = {"paused": paused, "recovered": recovered}
    return results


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


def _shell_ok(s: dict[str, Any]) -> bool:
    return bool(
        not s["bar"]["problems"]
        and s["bar"]["visible"]
        and s["bar"]["not_foreground"]
        and s["bar"]["agent_click_refused"] == "own_window_target"
        and s["passive"]["hit"] is None
        and s["passive"]["refusal"] == "no_target_window"
        and not s["pill"]["problems"]
        and s["pill"]["visible"]
        and s["pill"]["agent_click_refused"] == "own_window_target"
        and s["pill"]["audit_unexcluded"] == []
        and s["confirm"]["confirmed"] == ["r1"]
        and not s["confirm"]["cancelled"]
        and s["confirm"]["pill_hidden"]
        and s["confirm"]["running_again"]
        and s["confirm"]["focus_open"] is False
        and s["stop"] == {"pause_signals": 1, "paused": True}
        and not s["blocked_reasons"]
        and s["stop_button"]["survived_wm_close"]
        and s["stop_button"]["reachable_at_start"]
        and s["stop_button"]["gate_refuses"] == "shell_not_running"
        and all(v["paused"] and v["recovered"] for k, v in s["attacks"].items() if not k.endswith("_error"))
        and len(s["attacks"]) >= 12
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--capture", action="store_true", help="flash squares, prove exclusion")
    parser.add_argument("--shell", action="store_true", help="check the real command bar and review pill")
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
        if args.shell:
            shell = shell_checks(app)
            result["shell"] = shell
            ok = ok and _shell_ok(shell)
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
