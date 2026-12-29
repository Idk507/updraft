"""Background mode: act on a control through its UI Automation pattern, so the mouse pointer stays put.

``Background`` answers True (the pattern did it) or False (nothing was done: use SendInput). Once a pattern
has been called it never answers False because of an error, so one command is never carried out twice.

COM note for the reader: a pattern call can block for as long as the app's handler runs (a modal dialog),
so each action runs on a short-lived thread of its own with its own COM apartment and UIA client. COM
objects do not cross threads, so the control is found again there: the element under the click point whose
runtime id is the one in the snapshot. That is also the hit test: a control covered by another one is not
acted on behind its back.
"""

from __future__ import annotations

import ctypes.wintypes
import threading
from collections.abc import Callable
from typing import Any

from updraft_protocol import Element

from updraft_host.input.executor import Precondition, Unfinished
from updraft_host.overlay import winapi

WAIT_S = 1.0  # a pattern call still running after this is left to finish (a dialog it opened, say)

# UI Automation ids, from UIAutomationClient.h
INVOKE, VALUE, EXPAND_COLLAPSE, SELECTION_ITEM, TOGGLE = 10000, 10002, 10005, 10010, 10015
# What may lie on top of a control as a part of it: Image, Text, Custom, Group, Pane.
PARTS = (50006, 50020, 50025, 50026, 50033)
PARENTS = 6  # how far up from the element under the point the control may be
# What a click does, per control type: the first pattern the control has. ListItem and TreeItem are left to
# the mouse, because a click there also moves focus and often opens something, which Select does not.
CLICKS = {
    "Button": (INVOKE, TOGGLE, EXPAND_COLLAPSE),
    "Hyperlink": (INVOKE,),
    "MenuItem": (INVOKE, EXPAND_COLLAPSE),
    "CheckBox": (TOGGLE,),
    "RadioButton": (SELECTION_ITEM,),
    "TabItem": (SELECTION_ITEM,),
    "ComboBox": (EXPAND_COLLAPSE,),
}
# SetValue only in native toolkits: web and other custom fields may ignore it or miss the key events.
NATIVE = ("Win32", "WinForm", "WPF", "XAML", "Qt")
_INTERFACES = {
    INVOKE: "IUIAutomationInvokePattern",
    VALUE: "IUIAutomationValuePattern",
    EXPAND_COLLAPSE: "IUIAutomationExpandCollapsePattern",
    SELECTION_ITEM: "IUIAutomationSelectionItemPattern",
    TOGGLE: "IUIAutomationTogglePattern",
}


class _Uia:
    """A UIA client for the thread that makes it."""

    def __init__(self) -> None:
        from uiautomation import uiautomation as library

        from updraft_host.uia.live import _new_client

        shared = library._AutomationClient.instance()
        self._core = shared.UIAutomationCore
        self._client = _new_client(shared)

    def at(self, point: tuple[int, int], runtime_id: tuple[int, ...]) -> Any:
        """The control with ``runtime_id`` if a click at ``point`` would land on it, else None."""
        element = self._client.ElementFromPoint(ctypes.wintypes.POINT(*point))
        walker = self._client.ControlViewWalker
        for _ in range(PARENTS):
            if not element:
                return None
            if tuple(element.GetRuntimeId()) == runtime_id:
                return element
            if element.CurrentControlType not in PARTS:
                return None  # another control lies on top, a close button on a tab say
            element = walker.GetParentElement(element)
        return None

    def window(self, point: tuple[int, int]) -> int | None:
        """The top-level window at ``point``. Ask before anything can disable it: a disabled one is no
        longer found by point."""
        return winapi._root_window_at(*point)

    def window_enabled(self, window: int | None) -> bool:
        return bool(window and winapi._lib().IsWindowEnabled(window))

    def pattern(self, element: Any, pattern_id: int) -> Any:
        found = element.GetCurrentPattern(pattern_id)
        if not found:
            return None
        return found.QueryInterface(getattr(self._core, _INTERFACES[pattern_id]))


def _in_com_thread(work: Callable[[], None]) -> None:
    import comtypes

    comtypes.CoInitializeEx(0)  # type: ignore[no-untyped-call]  # multithreaded, as UIA advises
    try:
        work()  # its COM pointers are released when it returns
    finally:
        comtypes.CoUninitialize()  # type: ignore[no-untyped-call]


class _Attempt:
    """One action on its own thread. ``arm`` is the last step before anything that cannot be taken back."""

    def __init__(self, before: Callable[[], bool]) -> None:
        self._before = before
        self._lock = threading.Lock()
        self._given_up = False
        self.started = False
        self.focused = False  # the focus was moved, so the screen may no longer be the one that was checked
        self.done = False  # the action was carried out
        self.error: BaseException | None = None

    def arm(self) -> bool:
        with self._lock:
            if self._given_up or not self._before():
                return False
            self.started = True
            return True

    def may_focus(self, check: Callable[[], None]) -> bool:
        with self._lock:
            if self._given_up:
                return False
            check()
            self.focused = True
            return True

    def run(
        self,
        work: Callable[[_Attempt], bool],
        wait_s: float,
        apartment: Callable[[Callable[[], None]], None],
        *,
        slow_is_done: bool,
    ) -> bool:
        """``slow_is_done``: a call still running is what a click that opened a dialog looks like."""

        def body() -> None:
            try:
                self.done = work(self)
            except BaseException as exc:  # handed to the caller's thread
                self.error = exc

        thread = threading.Thread(target=apartment, args=(body,), name="uia-action", daemon=True)
        thread.start()
        thread.join(wait_s)
        if thread.is_alive():
            with self._lock:
                self._given_up = True  # if it has not acted yet, it never will
                started = self.started
            if not started:
                raise Precondition("the app was too busy, so nothing was done")
            if slow_is_done:
                return True
            raise Unfinished("the app was still busy, so it may or may not have been done")
        if self.error is None:
            return self.done
        if self.started:
            raise Unfinished("the app reported an error while it was being done") from self.error
        from updraft_host.input.gate import DispatchRefused

        if isinstance(self.error, DispatchRefused | Precondition):
            raise self.error
        if self.focused:
            raise Precondition("the screen may have changed, so nothing was done") from self.error
        return False  # it failed before doing anything: the mouse and keyboard can still do it


class Background:
    def __init__(
        self,
        runtime_id: Callable[[str], tuple[int, ...] | None],
        *,
        uia: Callable[[], Any] = _Uia,
        apartment: Callable[[Callable[[], None]], None] = _in_com_thread,
        wait_s: float = WAIT_S,
        mouse_only: set[tuple[int, ...]] | None = None,
    ) -> None:
        self._runtime_id, self._uia, self._apartment, self._wait_s = runtime_id, uia, apartment, wait_s
        # Controls that were too slow or got covered. The caller keeps it: one of these is made per command.
        self._mouse_only = set() if mouse_only is None else mouse_only

    def _wanted(self, element: Element) -> tuple[int, ...] | None:
        wanted = self._runtime_id(element.eid)
        return None if wanted in self._mouse_only else wanted

    def _run(
        self,
        wanted: tuple[int, ...],
        work: Callable[[_Attempt], bool],
        before: Callable[[], bool],
        done: bool,
    ) -> bool:
        try:
            return _Attempt(before).run(work, self._wait_s, self._apartment, slow_is_done=done)
        except Unfinished:
            raise
        except Precondition:
            self._mouse_only.add(wanted)  # asked again after a fresh look, it gets the mouse and keyboard
            raise

    def click(
        self,
        element: Element,
        point: tuple[int, int],
        check: Callable[[], None],
        before: Callable[[], bool],
    ) -> bool:
        """A plain left click. ``check`` raises if nothing may be done now; ``before`` is asked right before
        the pattern call, raises the same way, and answers False if only a real click will do."""
        patterns = CLICKS.get(element.type, ())
        wanted = self._wanted(element) if patterns else None
        if wanted is None:
            return False

        def work(attempt: _Attempt) -> bool:
            uia = self._uia()
            control = uia.at(point, wanted)
            if control is None or control.CurrentIsPassword or not control.CurrentIsEnabled:
                return False
            if element.type == "ComboBox":
                value = uia.pattern(control, VALUE)
                if value is not None and not value.CurrentIsReadOnly:
                    return False  # a click in an editable one puts the caret there
            for pattern_id in patterns:
                pattern = uia.pattern(control, pattern_id)
                if pattern is None:
                    continue
                if pattern_id == EXPAND_COLLAPSE:
                    state = pattern.CurrentExpandCollapseState  # 0 closed, 1 open, 3 nothing to open
                    if state not in (0, 1):
                        continue
                    act = pattern.Collapse if state else pattern.Expand
                else:
                    name = {INVOKE: "Invoke", TOGGLE: "Toggle", SELECTION_ITEM: "Select"}[pattern_id]
                    act = getattr(pattern, name)
                if element.type != "MenuItem":
                    window = uia.window(point)
                    if not attempt.may_focus(check):
                        return False
                    _focus(control)  # as a click would: a text box left behind commits what is in it
                    _still_there(uia, point, wanted, window)
                if not attempt.arm():
                    return False
                act()
                return True
            return False

        return self._run(wanted, work, before, True)

    def set_text(
        self,
        element: Element,
        point: tuple[int, int],
        text: str,
        *,
        clear: bool,
        check: Callable[[], None],
        before: Callable[[], bool],
    ) -> bool:
        """Fill an empty box, or replace what is in it. Appending is always typed."""
        if element.type != "Edit" or not (clear or element.value == ""):
            return False
        wanted = self._wanted(element)
        if wanted is None:
            return False

        def work(attempt: _Attempt) -> bool:
            uia = self._uia()
            control = uia.at(point, wanted)
            if control is None or control.CurrentIsPassword or not control.CurrentIsEnabled:  # INV-8
                return False
            if control.CurrentFrameworkId not in NATIVE:
                return False
            value = uia.pattern(control, VALUE)
            if value is None or value.CurrentIsReadOnly:
                return False
            window = uia.window(point)
            if not attempt.may_focus(check):
                return False
            control.SetFocus()  # the box keeps the focus, as after a click: Enter goes to it
            _still_there(uia, point, wanted, window)
            if not control.CurrentHasKeyboardFocus:
                return False
            old = value.CurrentValue or ""
            if (old and not clear) or not attempt.arm():
                return False
            value.SetValue(text)
            new = (value.CurrentValue or "").replace("\r\n", "\n")
            if new == text:
                return True
            # an unchanged box may have taken the text and cleared itself, so it is not typed again
            raise Unfinished("the box did not take the text as it was given")

        return self._run(wanted, work, before, False)


def _still_there(uia: Any, point: tuple[int, int], runtime_id: tuple[int, ...], window: int | None) -> None:
    """Moving the focus runs the app's code, which may have put a dialog over the control, or opened a modal
    one elsewhere, which disables the control's window (INV-5)."""
    if not uia.window_enabled(window):
        raise Precondition("the window is now waiting on a dialog, so nothing was done")
    control = uia.at(point, runtime_id)
    if control is None or control.CurrentIsPassword or not control.CurrentIsEnabled:
        raise Precondition("something came up over the control, so nothing was done")


def _focus(control: Any) -> None:
    try:
        control.SetFocus()
    except Exception:  # not everything can take focus; the pattern works without it
        return
