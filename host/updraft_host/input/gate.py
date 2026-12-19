"""The dispatch gate: the checks the input executor makes immediately before every agent input event.

``DispatchGate.check()`` returns normally only when ALL of these hold, and raises ``DispatchRefused`` for the
first one that does not (fail closed: a check that cannot be answered counts as a refusal):

1. The guard's ``Local\\UpdraftPause`` event exists and is not set (INV-2, INV-3). A missing event means the
   guard process is not running, so there is no hard stop, so there is no input. (The event's existence is
   taken as the guard's; the guard must create it with ``ERROR_ALREADY_EXISTS`` checked, because any process
   in the session could otherwise create the name first and never set it.)
2. The overlay shell says the agent may act: running, not blocked, no review pending (INV-2, INV-5). This
   holds even if the host forgot to set the event after a block.
3. No Updraft overlay can currently take keyboard focus (INV-7). While the command bar is open for the user
   to type in, an agent keystroke would land in Updraft's own text field and be read back as a user
   instruction.
4. Keyboard events: the foreground window is not one of Updraft's own windows (INV-7). The agent never types
   into its own UI. No foreground window at all is also a refusal: there is nothing to act on.
5. Pointer events: a window is under the target point and it is not one of Updraft's own (INV-5, INV-7).
   Without this an agent click could land on Confirm and approve its own review. Click-through overlays are
   skipped by the OS hit test, so a highlight drawn over a button does not block clicking that button.

Contract for the executor (the gate cannot enforce this part):

* A click goes where the cursor is when the button event is processed, not where it was asked to go. So the
  executor moves first, then calls ``check_cursor()`` (the same pointer check at the REAL cursor position)
  immediately before each button-down, and sends move, down and up in one ``SendInput`` call with absolute
  coordinates over the virtual desktop. A drag is checked at both ends.
* A control that sits under the bar is not clickable for the agent either (the click would hit the bar), so
  a refusal here means "move the bar or re-plan", not "retry".
* ``check()`` is a precondition, not a lock: the window between the check and the Win32 call is not zero, so
  the executor calls it once per input event, never once per plan step. The user-input-wins check (INV-1)
  is separate and lives in the executor, driven by the guard's low-level hooks.

Qt-free on purpose: the executor runs off the UI thread and must not import PySide6.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from updraft_host.overlay import winapi

InputKind = Literal["key", "pointer"]


class DispatchRefused(RuntimeError):
    """The executor must not send this input. ``code`` is stable (for the audit log), ``str`` is readable."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


@dataclass
class DispatchGate:
    overlay_can_take_focus: Callable[[], bool]
    agent_may_act: Callable[[], bool]
    pause_state: Callable[[], bool | None] = winapi.pause_event_state
    foreground_pid: Callable[[], int | None] = winapi.foreground_window_pid
    window_at: Callable[[int, int], int | None] = winapi.window_at_point
    cursor_pos: Callable[[], tuple[int, int]] = winapi.cursor_position
    own_pid: Callable[[], int] = field(default=os.getpid)

    def check(self, kind: InputKind, point: tuple[int, int] | None = None) -> None:
        """Raise ``DispatchRefused`` unless this input may be sent now. ``point`` (screen pixels) is required
        for pointer events."""
        self._check_pause()
        self._check_shell()
        self._check_overlay_focus()
        if kind == "key":
            self._check_foreground()
        elif kind == "pointer":
            self._check_pointer_target(point)
        else:
            raise DispatchRefused("unknown_kind", f"unknown input kind {kind!r}")

    def check_running(self) -> None:
        """For tool actions (terminal, files, web), which send no input events: the pause event and the shell
        state only. Called before a tool starts and repeatedly while it runs (INV-2, INV-3)."""
        self._check_pause()
        self._check_shell()

    def check_glide(self) -> None:
        """Between two points of the pointer's glide to a target: the pause event, the shell state and the
        overlay focus. The window under a point on the way is not checked: only where it ends up matters."""
        self._check_pause()
        self._check_shell()
        self._check_overlay_focus()

    def check_cursor(self) -> None:
        """The pointer check at the cursor's REAL position. Call it immediately before each button-down."""
        point = self._probe("cursor_unreadable", "the cursor position", self.cursor_pos)
        self.check("pointer", point)

    def _probe[T](self, code: str, what: str, call: Callable[[], T]) -> T:
        try:
            return call()
        except Exception as exc:
            raise DispatchRefused(code, f"could not read {what} ({exc})") from exc

    def _check_pause(self) -> None:
        paused = self._probe("pause_unreadable", "the pause event", self.pause_state)
        if paused is None:
            raise DispatchRefused("no_guard", "the guard's pause event is missing, so there is no hard stop")
        if paused:
            raise DispatchRefused("paused", "the session is paused")

    def _check_shell(self) -> None:
        if not self._probe("shell_unreadable", "the overlay shell state", self.agent_may_act):
            raise DispatchRefused("shell_not_running", "the overlay shell is not in a running state")

    def _check_overlay_focus(self) -> None:
        if self._probe("focus_unreadable", "the overlay focus state", self.overlay_can_take_focus):
            raise DispatchRefused("overlay_has_focus", "an Updraft window is open for the user to type in")

    def _check_foreground(self) -> None:
        foreground = self._probe("foreground_unreadable", "the foreground window", self.foreground_pid)
        if foreground is None:
            raise DispatchRefused("no_foreground", "there is no foreground window to act on")
        if foreground == self.own_pid():
            raise DispatchRefused("own_window_foreground", "an Updraft window is in the foreground")

    def _check_pointer_target(self, point: tuple[int, int] | None) -> None:
        if point is None:
            raise DispatchRefused("no_target_point", "a pointer event needs a target point")
        owner = self._probe(
            "target_unreadable", "the window under the pointer", lambda: self.window_at(*point)
        )
        if owner is None:
            raise DispatchRefused("no_target_window", "no window is at the target point")
        if owner == self.own_pid():
            raise DispatchRefused("own_window_target", "the target point is on an Updraft window")
