"""The input executor: turns one approved command into real input, or refuses.

Every event goes through ``DispatchGate`` (pause event, shell state, focus, own windows) AND the target check:
the window that would receive the event must belong to the one allowlisted process the session is bound to
(ADR 0006). Both are re-checked per event, and again at the real cursor position before a button goes down.

Background mode: a plain click, or filling a box, is done through the control's UIA pattern where there is one
(``uia/actions.py``), after the same checks; the pointer is not moved. Everything else is SendInput.
"""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from updraft_protocol import Command, Element

from updraft_host.input import sendinput as si
from updraft_host.input.gate import DispatchGate, DispatchRefused
from updraft_host.input.glide import glide_path


class Precondition(RuntimeError):
    """The world is not what the plan assumed. Re-plan."""


class Unfinished(Precondition):
    """Cut off after it started: it may have had its effect, so it must not be blindly repeated (S4)."""


# https://learn.microsoft.com/en-us/windows/win32/inputdev/virtual-key-codes (Windows 2000 and later)
_VK = {
    "enter": 0x0D, "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "space": 0x20,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "escape": 0x1B,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "medianext": 0xB0, "mediaprev": 0xB1, "mediaplaypause": 0xB3,
    "a": 0x41, "c": 0x43, "f": 0x46, "l": 0x4C, "n": 0x4E, "p": 0x50,
    "t": 0x54, "s": 0x53, "y": 0x59, "z": 0x5A,
}  # fmt: skip
_MODIFIERS = {"ctrl": 0x11, "shift": 0x10}
_EXTENDED = {0x2E, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22}


def combo_events(keys: str) -> list[si.INPUT]:
    """Down and up events for a combination such as ``ctrl+a``, as ONE sequence so no key can be left held.
    Win and Alt are deliberately not expressible."""
    *mods, last = keys.lower().replace(" ", "").split("+")
    if last not in _VK or any(m not in _MODIFIERS for m in mods):
        raise Precondition(f"the executor cannot press {keys!r}")
    vk = _VK[last]
    held = [_MODIFIERS[m] for m in mods]
    ext = vk in _EXTENDED
    return [
        *(si.key(m) for m in held),
        si.key(vk, extended=ext),
        si.key(vk, up=True, extended=ext),
        *(si.key(m, up=True) for m in reversed(held)),
    ]


class BackgroundActions(Protocol):
    """``uia.actions.Background``. True: done. False: nothing was done, use SendInput."""

    def click(
        self,
        element: Element,
        point: tuple[int, int],
        check: Callable[[], None],
        before: Callable[[], bool],
    ) -> bool: ...

    def set_text(
        self,
        element: Element,
        point: tuple[int, int],
        text: str,
        *,
        clear: bool,
        check: Callable[[], None],
        before: Callable[[], bool],
    ) -> bool: ...


@dataclass
class Executor:
    gate: DispatchGate
    target_pid: int
    focus_is_password: Callable[[], bool]
    send: Callable[[Sequence[si.INPUT]], None] = si.send
    desktop: Callable[[], tuple[int, int, int, int]] = si.virtual_desktop
    sleep: Callable[[float], None] = time.sleep
    char_delay: float = field(default=0.01)
    glide_ms: int = 0  # 0: the pointer jumps. Otherwise it travels to its target in about this many ms (R4)
    announce: Callable[[tuple[int, int], tuple[int, int], int], None] | None = (
        None  # (from, to, ms), for the cursor
    )
    background: BackgroundActions | None = None
    root_at: Callable[[int, int], int | None] | None = None  # the top-level window at a point, for a drop
    sent_input: bool = field(default=False, init=False)  # True from the first attempt to send anything (S4)

    def run(
        self,
        command: Command,
        element: Element | None,
        *,
        approved: bool = False,
        drop: Element | None = None,
    ) -> None:
        """Perform ``command``. Raises ``DispatchRefused`` or ``Precondition`` otherwise; ``Unfinished`` if
        a precondition failed after input had already gone out."""
        try:
            self._perform(command, element, approved=approved, drop=drop)
        except Unfinished:
            raise
        except Precondition as exc:
            if not self.sent_input:
                raise
            raise Unfinished(str(exc)) from exc

    def _perform(
        self, command: Command, element: Element | None, *, approved: bool, drop: Element | None
    ) -> None:
        if command.verdict not in ("allow", "confirm"):
            raise DispatchRefused("denied", "the safety gate did not allow this command")
        if command.verdict == "confirm" and not approved:
            raise DispatchRefused("not_approved", "this command needs the user's approval first (INV-5)")
        kind, args = command.kind, command.args
        if (
            kind == "type"
            and args.get("clear")
            and not approved
            and element is not None
            and element.value != ""
        ):
            raise DispatchRefused(
                "not_approved", "replacing text that is already there needs approval (INV-5)"
            )
        if kind == "press":
            events = combo_events(str(args.get("keys", "")))
            self._check_key()
            self._send_keys(events)
            return
        if element is None:
            raise Precondition("the target control is no longer there")
        point = _centre(element)
        if kind == "click":
            if not self._background_click(element, point):
                self._click(point, times=1)
        elif kind == "double_click":
            self._click(point, times=2)
        elif kind == "right_click":
            self._click(point, times=1, down=si.RIGHTDOWN, up=si.RIGHTUP)
        elif kind == "hover":
            self._pointer(point, lambda _d: [])
            self.sleep(0.4)  # a tooltip or a menu that opens on hover needs a moment
        elif kind == "drag":
            if drop is None:
                raise Precondition("the control to drop it on is no longer there")
            self._drag(point, _centre(drop))
        elif kind == "scroll":
            amount = int(args.get("amount", -3))
            self._pointer(point, lambda d: [si.mouse(si.WHEEL, *point, d, amount * si.WHEEL_DELTA)])
        elif kind == "type":
            text = str(args.get("text", "")).replace("\r\n", "\n")
            _check_typable(text, element)  # before the click, so nothing is left half-typed
            if self._background_type(element, point, text, clear=bool(args.get("clear"))):
                return
            self._click(point, times=1)
            self.sleep(0.2)
            self._type(text, clear=bool(args.get("clear")), element=element)
        else:
            raise Precondition(f"nothing to execute for {kind!r}")

    def _background_click(self, element: Element, point: tuple[int, int]) -> bool:
        if self.background is None:
            return False
        check, before = self._background_checks(point)
        check()
        done = self.background.click(element, point, check, before)
        if done:
            self._show(point)
        return done

    def _background_type(self, element: Element, point: tuple[int, int], text: str, *, clear: bool) -> bool:
        if self.background is None:
            return False
        check, before = self._background_checks(point)
        check()
        done = self.background.set_text(element, point, text, clear=clear, check=check, before=before)
        if done:
            self._show(point)
        return done

    def _background_checks(self, point: tuple[int, int]) -> tuple[Callable[[], None], Callable[[], bool]]:
        """The checks a click at ``point`` gets, for an action that goes through UIA instead."""

        def check() -> None:
            self.gate.check("pointer", point)
            self._owns(self.gate.window_at(*point))

        def before() -> bool:
            check()
            if self.gate.foreground_pid() != self.target_pid:
                return False  # a real click brings the app to the front, which later key presses need
            self.gate.check("key")
            self.sent_input = True
            return True

        return check, before

    def _show(self, point: tuple[int, int]) -> None:
        """Fly the companion cursor to what was just done, since the pointer did not go there."""
        if self.announce is not None and self.glide_ms > 0:
            with contextlib.suppress(Exception):
                self.announce(self.gate.cursor_pos(), point, self.glide_ms)

    def _owns(self, pid: int | None) -> None:
        if pid is None or pid != self.target_pid:
            raise DispatchRefused("not_the_target_app", "that would reach a window outside the allowed app")

    def _check_key(self) -> None:
        self.gate.check("key")
        self._owns(self.gate.foreground_pid())

    def _emit(self, events: Sequence[si.INPUT]) -> None:
        self.sent_input = True  # before the call: one that fails may have injected part of it
        self.send(events)

    def _send_keys(self, events: list[si.INPUT]) -> None:
        try:
            self._emit(events)
        except OSError:
            # Part of the sequence may have gone in. Releasing a key is always safe: release them all (INV-1).
            with contextlib.suppress(OSError):
                self.send([e for e in events if e.ki.dwFlags & si.KEY_UP])
            raise

    def _check_password(self) -> None:
        try:
            password = self.focus_is_password()
        except Exception as exc:
            raise DispatchRefused(
                "focus_unreadable", "could not tell whether a password field has focus"
            ) from exc
        if password:
            raise DispatchRefused("password_field", "a password field has focus (INV-8)")

    def _pointer(self, point: tuple[int, int], events: Callable[[Any], list[si.INPUT]]) -> None:
        desktop = self.desktop()
        self.gate.check("pointer", point)
        self._owns(self.gate.window_at(*point))
        self._glide(point, desktop)
        self.gate.check_glide()  # the last pause check was before the previous step and a short sleep
        self._emit([si.mouse(0, *point, desktop)])
        self.sleep(0.05)
        where = self.gate.cursor_pos()
        if abs(where[0] - point[0]) > 2 or abs(where[1] - point[1]) > 2:
            raise DispatchRefused("cursor_moved", "the pointer is not where it was put")
        self.gate.check_cursor()
        self._owns(self.gate.window_at(*where))
        final = events(desktop)
        if final:
            self._emit(final)

    def _glide(self, point: tuple[int, int], desktop: tuple[int, int, int, int]) -> None:
        """Travel to ``point`` along an ease-out path instead of jumping. The target was already checked; each
        step on the way checks the pause event again; the final move and the real-position check follow."""
        if self.glide_ms <= 0:
            return
        try:
            start = self.gate.cursor_pos()
        except Exception:  # no glide is better than no click; the final move still checks
            return
        path = glide_path(start, point)[:-1]  # the last point is sent by the caller
        if not path:
            return
        self.gate.check_glide()  # a glide that starts paused must not even fly the companion cursor
        if self.announce is not None:
            with contextlib.suppress(Exception):
                self.announce(start, point, self.glide_ms)
        for step in path:
            self.gate.check_glide()
            self._emit([si.mouse(0, *step, desktop)])
            self.sleep(self.glide_ms / 1000 / (len(path) + 1))

    def _click(
        self, point: tuple[int, int], *, times: int, down: int = si.LEFTDOWN, up: int = si.LEFTUP
    ) -> None:
        def events(desktop: Any) -> list[si.INPUT]:
            one = [si.mouse(down, *point, desktop), si.mouse(up, *point, desktop)]
            return [si.mouse(0, *point, desktop), *(one * times)]

        self._pointer(point, events)

    def _drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        """Hold the left button from ``start`` to ``end``. Both ends get the checks a click gets; on the way
        each step checks the pause event. It is put down only on the window that was at ``end`` before the
        pick-up. However it ends, the button does not stay down."""
        self.gate.check("pointer", end)  # not even picked up if it could not be put down
        self._owns(self.gate.window_at(*end))
        window = self.root_at(*end) if self.root_at else None
        if window is None:
            raise DispatchRefused("no_target_window", "I cannot tell which window it would be dropped on")
        held = released = False

        def press(desktop: Any) -> list[si.INPUT]:
            nonlocal held
            held = True  # before the send: one that fails may have pressed the button
            return [si.mouse(0, *start, desktop), si.mouse(si.LEFTDOWN, *start, desktop)]

        try:
            self._pointer(start, press)
            desktop = self.desktop()
            path = glide_path(start, end) or [end]
            for step in path:  # moved in steps: a jump is not seen as a drag by every app
                self._hold(max(self.glide_ms, 300) / 1000 / len(path))
                self._emit([si.mouse(0, *step, desktop)])
            self._hold(0.2)  # the target reacts to what is over it
            where = self.gate.cursor_pos()
            if abs(where[0] - end[0]) > 2 or abs(where[1] - end[1]) > 2:
                raise DispatchRefused("cursor_moved", "the pointer is not where it was put")
            self.gate.check_cursor()
            self._owns(self.gate.window_at(*where))
            if self.root_at is None or self.root_at(*where) != window:
                raise DispatchRefused(
                    "drop_window_changed", "another window is now where it would be dropped"
                )
            self._emit([si.mouse(si.LEFTUP, *end, desktop)])
            released = True
        finally:
            if held and not released:
                self._abandon_drag(start)

    def _hold(self, seconds: float) -> None:
        """Wait with the button down, in slices, so a pause is seen well within 100 ms (INV-1)."""
        steps = max(1, math.ceil(seconds / 0.02))
        for _ in range(steps):
            self.sleep(seconds / steps)
            self.gate.check_glide()

    def _abandon_drag(self, start: tuple[int, int]) -> None:
        """Release, whatever happened: a held button is released on a pause (INV-1). If the drag was cut off
        for another reason, Esc first cancels it and the pointer goes back to ``start``, for apps that ignore
        Esc. After a pause no key is sent (INV-2), so the item is dropped where the pointer is."""
        with contextlib.suppress(Exception):
            self.gate.check_glide()  # raises when paused or stopped
            if self.gate.foreground_pid() == self.target_pid:
                self._send_keys(combo_events("escape"))
        with contextlib.suppress(Exception):
            self.gate.check_glide()
            self._emit([si.mouse(0, *start, self.desktop())])
        with contextlib.suppress(OSError):
            self.send([si.release(si.LEFTUP)])

    def _type(self, text: str, *, clear: bool, element: Element) -> None:
        self._check_password()
        if clear:
            self._check_key()
            self._send_keys(combo_events("ctrl+a"))
            self._check_key()
            self._send_keys(combo_events("backspace"))
        # The click may have put the caret mid-text. Text fields only: End changes a list or spinner value.
        elif element.value and element.type in ("Edit", "Document"):
            self._check_key()
            # End alone stops at the end of a line, also a wrapped one, and the value here may be cut short.
            self._send_keys(combo_events("ctrl+end"))
        for char in text:
            self._check_key()
            self._check_password()
            if char == "\n":
                self._send_keys(combo_events("enter"))
            else:
                units = char.encode("utf-16-le")
                events: list[si.INPUT] = []
                for i in range(0, len(units), 2):
                    unit = units[i] | (units[i + 1] << 8)
                    events += [si.unicode_char(unit), si.unicode_char(unit, up=True)]
                self._emit(events)
            self.sleep(self.char_delay)


def _check_typable(text: str, element: Element) -> None:
    for char in text:
        if char == "\n":
            # In a single-line field Enter usually submits the form, which nobody approved.
            if element.type != "Document":
                raise Precondition("the text has a line break and this is a single-line field")
        elif ord(char) < 0x20:
            raise Precondition("the text contains a control character")
        elif 0xD800 <= ord(char) <= 0xDFFF:
            raise Precondition("the text contains half of a character")


def _centre(element: Element) -> tuple[int, int]:
    left, top, right, bottom = element.bounds
    if right <= left or bottom <= top:
        raise Precondition("the target control has no size on screen")
    return (left + right) // 2, (top + bottom) // 2
