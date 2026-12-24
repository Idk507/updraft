"""Live UI Automation snapshots of the target window, for planning and for re-checking a control.

COM note for the reader: UI Automation objects belong to the thread that created them, so a ``LiveUia``
is created and used on one thread only (the host's worker thread).

INV-8: ``IsPassword`` is read before anything else about a control. A password field is left out
entirely: not its name, not its value, not its existence.

Observation binding (docs/proposals/scope-controls.md, S3): each snapshot has an id, and ``recheck`` lets a
command through only if the window and the control it was planned for are still what that snapshot showed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from updraft_protocol import Command, Element, UiaSnapshot, WindowInfo

from updraft_host.input.allowlist import TargetWindow

KEEP = {
    "Button", "Edit", "Document", "CheckBox", "RadioButton", "ComboBox", "Spinner", "Slider",
    "ListItem", "TreeItem", "TabItem", "MenuItem", "Hyperlink", "Text",
}  # fmt: skip
MAX_ELEMENTS = 150
MAX_DEPTH = 12
MAX_VALUE = 200
MAX_READ = 100_000  # how much of a document is read to find its end
# Controls whose value is their text, and which are sometimes named after it.
TEXT_KINDS = ("Edit", "Document", "ComboBox", "Spinner")
TOLERANCE = 8  # physical pixels an edge of a control may move inside its window and still be the same one

Rect = tuple[int, int, int, int]


class ScreenChanged(RuntimeError):
    """The screen is not the one the command was planned from. Nothing was done: look again.

    The text reaches the planner as the reason, so it never contains anything read from the screen (INV-7)."""


@dataclass(frozen=True)
class Identity:
    """What makes a control the same one. Its value is left out: it may change while we look."""

    type: str
    name: str
    automation_id: str
    rect: Rect  # measured from the window's corner, so moving the whole window changes nothing

    def same_as(self, other: Identity) -> bool:
        if (self.type, self.name, self.automation_id) != (other.type, other.name, other.automation_id):
            return False
        return all(abs(a - b) <= TOLERANCE for a, b in zip(self.rect, other.rect, strict=True))


def _identity(control: Any, element: Element, corner: tuple[int, int]) -> Identity:
    return Identity(element.type, element.name, _automation_id(control), _relative(element.bounds, corner))


def _automation_id(control: Any) -> str:
    try:
        return str(control.AutomationId)[:MAX_VALUE]
    except Exception:
        return ""


def _corner(window: Any) -> tuple[int, int]:
    rect = window.BoundingRectangle
    return int(rect.left), int(rect.top)


def _relative(bounds: Rect, corner: tuple[int, int]) -> Rect:
    x, y = corner
    return bounds[0] - x, bounds[1] - y, bounds[2] - x, bounds[3] - y


def _type_of(control: Any) -> str:
    return str(control.ControlTypeName).removesuffix("Control")


def _short(text: str) -> str:
    """The start and the end: the planner has to see where new text went."""
    half = (MAX_VALUE - 3) // 2
    return text if len(text) <= MAX_VALUE else f"{text[:half]} … {text[-half:]}"


def _value_of(control: Any, kind: str) -> str | None:
    """The whole value, for comparing. Only ``_short`` of it leaves this module."""
    try:
        if kind in TEXT_KINDS:
            pattern = control.GetValuePattern()
            if pattern is None and kind == "Document":
                text = control.GetTextPattern()
                return None if text is None else str(text.DocumentRange.GetText(MAX_READ))
            return None if pattern is None else str(pattern.Value)
        if kind == "CheckBox":
            pattern = control.GetTogglePattern()
            return None if pattern is None else ("checked" if pattern.ToggleState else "unchecked")
        if kind == "RadioButton":
            pattern = control.GetSelectionItemPattern()
            return None if pattern is None else ("selected" if pattern.IsSelected else "not selected")
    except Exception:
        return None
    return None


def _name_of(control: Any, kind: str) -> str:
    """Cut the same way as the value, so a box named after its text is still seen to be (INV-9)."""
    name = str(control.Name)
    return _short(name) if kind in TEXT_KINDS else name[:MAX_VALUE]


def _describe(control: Any, eid: str) -> Element | None:
    if bool(control.IsPassword):
        return None
    kind = _type_of(control)
    if kind not in KEEP or bool(control.IsOffscreen):
        return None
    rect = control.BoundingRectangle
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    name = _name_of(control, kind)
    value = _value_of(control, kind)
    if value is not None:
        # A document read up to the limit does not show its end: give only the start.
        value = value[: MAX_VALUE - 2] + " …" if len(value) >= MAX_READ else _short(value)
    if kind == "Text":
        try:  # status labels often carry their live text in the description
            help_text = str(control.GetPropertyValue(30013) or "") or str(
                control.GetPropertyValue(30159) or ""
            )
        except Exception:
            help_text = ""
        value = help_text[:MAX_VALUE] or None
    return Element(
        eid=eid,
        type=kind,
        name=name,
        value=value,
        bounds=(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
        enabled=bool(control.IsEnabled),
        focused=bool(control.HasKeyboardFocus),
    )


class LiveUia:
    def __init__(self, auto: Any = None) -> None:
        if auto is None:
            import uiautomation as auto  # Windows-only, imported lazily so tests run anywhere
        self._auto = auto
        self._controls: dict[str, tuple[Any, Identity, str | None]] = {}  # control, identity, value then
        self._focus: Identity | None = None
        self._observation = ""
        self._hwnd = 0
        self._enabled = True

    def snapshot(self, hwnd: int, title: str, process: str) -> UiaSnapshot:
        self._controls, self._observation = {}, ""  # until this one is complete, nothing is bound to it
        root = self._auto.ControlFromHandle(hwnd)
        if root is None:
            raise LookupError("the target window is gone")
        corner = _corner(root)
        self._enabled = bool(root.IsEnabled)
        elements: list[Element] = []

        def visit(control: Any, depth: int) -> None:
            if depth > MAX_DEPTH or len(elements) >= MAX_ELEMENTS:
                return
            for child in control.GetChildren():
                if len(elements) >= MAX_ELEMENTS:
                    return
                try:
                    if bool(child.IsPassword):
                        continue
                    element = _describe(child, f"e{len(elements) + 1}")
                    if element is not None:
                        identity = _identity(child, element, corner)
                        elements.append(element)
                        whole = _value_of(child, element.type)  # kept here only, to notice any edit
                        self._controls[element.eid] = (child, identity, whole)
                except Exception:  # a control can vanish while we read it  # noqa: S112
                    continue
                visit(child, depth + 1)

        visit(root, 1)
        self._focus = self._focused(corner)
        self._hwnd, self._observation = hwnd, uuid.uuid4().hex
        return UiaSnapshot(
            id=self._observation,
            window=WindowInfo(hwnd=hwnd, title=title, process=process),
            elements=elements,
        )

    def _focused(self, corner: tuple[int, int]) -> Identity | None:
        """The control with the keyboard focus, or None if that cannot be read."""
        try:
            control = self._auto.GetFocusedControl()
            if control is None:
                return None
            if bool(control.IsPassword):  # INV-8: nothing else about it is read
                return Identity("password", "", "", (0, 0, 0, 0))
            r = control.BoundingRectangle
            bounds = (int(r.left), int(r.top), int(r.right), int(r.bottom))
            name = _name_of(control, _type_of(control))
            return Identity(_type_of(control), name, _automation_id(control), _relative(bounds, corner))
        except Exception:
            return None

    def recheck(
        self,
        command: Command,
        pid: int,
        front: TargetWindow | None,
        owner: Callable[[int], int | None],
    ) -> Element | None:
        """Immediately before dispatch: the control ``command`` acts on as it is now (None for a key press).

        Raises ``ScreenChanged`` unless this is still what the command was planned from: the same snapshot,
        the same window of the same process with no other window of that app in front of it, and the same
        control, or for a key press the same keyboard focus."""
        if not command.observation or command.observation != self._observation:
            raise ScreenChanged("it was planned from an older look at the screen")
        try:
            return self._still_there(command, pid, front, owner)
        except ScreenChanged:
            raise
        except Exception as exc:  # reading a window or control that is closing raises
            raise ScreenChanged("the window I was looking at is gone or changing") from exc

    def _still_there(
        self,
        command: Command,
        pid: int,
        front: TargetWindow | None,
        owner: Callable[[int], int | None],
    ) -> Element | None:
        root = self._auto.ControlFromHandle(self._hwnd)
        if root is None or owner(self._hwnd) != pid:
            raise ScreenChanged("the window I was looking at is gone")
        if front is not None and front.pid == pid and front.hwnd != self._hwnd:
            raise ScreenChanged("another window of the app is in front now")
        if self._enabled and not root.IsEnabled:  # a modal dialog disables the window behind it
            raise ScreenChanged("the window is now waiting on a dialog")
        corner = _corner(root)
        if command.kind == "press":
            focus = self._focused(corner)
            # a focus that cannot be read cannot be compared, so the key is not pressed
            if focus is None or self._focus is None:
                raise ScreenChanged("the keyboard focus cannot be read")
            if not self._focus.same_as(focus):
                raise ScreenChanged("the keyboard focus moved since I looked")
            return None
        entry = self._controls.get(command.target or "")
        if entry is None:
            raise ScreenChanged("the target control was not on the screen I looked at")
        control, seen, value = entry
        element = _describe(control, command.target or "")
        if element is None or not seen.same_as(_identity(control, element, corner)):
            raise ScreenChanged("the target control moved, changed or went away since I looked")
        if not element.enabled:  # the same control, but it would ignore the click (or was always greyed out)
            raise ScreenChanged("the target control is greyed out")
        if command.kind == "type" and command.args.get("clear") and _value_of(control, element.type) != value:
            raise ScreenChanged("the text in that box changed since I looked")
        return element

    def focus_is_password(self) -> bool:
        focused = self._auto.GetFocusedControl()
        if focused is None:
            raise LookupError("nothing has keyboard focus")
        return bool(focused.IsPassword)
