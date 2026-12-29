"""Live UI Automation snapshots of the target window, for planning and for re-checking a control.

COM note for the reader: UI Automation objects belong to the thread that created them, so a ``LiveUia``
is created and used on one thread only (the host's worker thread).

INV-8: ``IsPassword`` is read before anything else about a control. A password field is left out
entirely: not its name, not its value, not its existence.

Observation binding (docs/proposals/scope-controls.md, S3): each snapshot has an id, and ``recheck`` lets a
command through only if the window and the control it was planned for are still what that snapshot showed.

A snapshot is read in one cross-process call with a UIA cache request (web pages are too big to walk control
by control), falling back to the walk. Only the snapshot reads the cache: ``recheck`` reads live properties.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from updraft_protocol import Command, Element, UiaSnapshot, WindowInfo

from updraft_host.input.allowlist import TargetWindow

KEEP = {
    "Button", "Edit", "Document", "CheckBox", "RadioButton", "ComboBox", "Spinner", "Slider",
    "ListItem", "TreeItem", "TabItem", "MenuItem", "Hyperlink", "Text",
}  # fmt: skip
MAX_ELEMENTS = 250
MAX_DEPTH = 60
MAX_SEEN = 5000  # candidates read before choosing
TEXT_SHARE = 50  # places kept for Text when the controls alone would fill the snapshot
TIME_LIMIT = 4.0  # seconds after which the walk stops with what it has
TRANSACTION_MS = 3000  # the longest one call into the app may take
WARMUP_LIMIT = 1.5  # how long a Chromium page is given to build its accessibility tree
WARMUP_STEP = 0.25
MAX_VALUE = 200
MAX_TEXT_NAME = 1000  # a paragraph of a page is its name: enough to read or copy it, marked when cut
MAX_READ = 100_000  # how much of a document is read to find its end
# Controls whose value is their text, and which are sometimes named after it.
TEXT_KINDS = ("Edit", "Document", "ComboBox", "Spinner")
TOLERANCE = 8  # physical pixels an edge of a control may move inside its window and still be the same one

Rect = tuple[int, int, int, int]

# UI Automation ids, from UIAutomationClient.h
RUNTIME_ID, BOUNDS, CONTROL_TYPE, NAME, FOCUSED, ENABLED = 30000, 30001, 30003, 30005, 30008, 30010
AUTOMATION_ID, HELP_TEXT, IS_PASSWORD, OFFSCREEN, FULL_DESCRIPTION = 30011, 30013, 30019, 30022, 30159
HAS_SELECTION, HAS_TOGGLE, HAS_VALUE, VALUE, SELECTED, TOGGLE = 30036, 30041, 30043, 30045, 30079, 30086
CACHED = (
    RUNTIME_ID, BOUNDS, CONTROL_TYPE, NAME, FOCUSED, ENABLED, AUTOMATION_ID, HELP_TEXT, IS_PASSWORD,
    OFFSCREEN, FULL_DESCRIPTION, HAS_SELECTION, HAS_TOGGLE, HAS_VALUE, VALUE, SELECTED, TOGGLE,
)  # fmt: skip
SCOPE_DESCENDANTS, SCOPE_SUBTREE = 4, 7
CUIAUTOMATION8 = "{e22ad333-b25f-460c-83d0-0581107395c9}"  # the client that has settable timeouts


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
    if kind == "Text":
        return name if len(name) <= MAX_TEXT_NAME else f"{name[: MAX_TEXT_NAME - 2]} \u2026"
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


class _Cached:
    """One element of a cached subtree, read like a ``uiautomation`` control without leaving the process."""

    def __init__(self, auto: Any, element: Any, hidden: frozenset[tuple[int, ...]]) -> None:
        self._auto, self._element, self._hidden = auto, element, hidden

    def GetPropertyValue(self, property_id: int) -> Any:
        return self._element.GetCachedPropertyValue(property_id)

    @property
    def IsPassword(self) -> bool:
        # What lies under a password field is promoted past the tree filter, and is left out as it is.
        if self._hidden and tuple(self.GetPropertyValue(RUNTIME_ID)) in self._hidden:
            return True
        return bool(self.GetPropertyValue(IS_PASSWORD))

    @property
    def ControlTypeName(self) -> str:
        return str(self._auto.ControlTypeNames[self.GetPropertyValue(CONTROL_TYPE)])

    @property
    def Name(self) -> str:
        return str(self.GetPropertyValue(NAME) or "")

    @property
    def AutomationId(self) -> str:
        return str(self.GetPropertyValue(AUTOMATION_ID) or "")

    @property
    def BoundingRectangle(self) -> Any:
        return self._element.CachedBoundingRectangle

    @property
    def IsOffscreen(self) -> bool:
        return bool(self.GetPropertyValue(OFFSCREEN))

    @property
    def IsEnabled(self) -> bool:
        return bool(self.GetPropertyValue(ENABLED))

    @property
    def HasKeyboardFocus(self) -> bool:
        return bool(self.GetPropertyValue(FOCUSED))

    def GetValuePattern(self) -> Any:
        if not self.GetPropertyValue(HAS_VALUE):
            return None
        return SimpleNamespace(Value=str(self.GetPropertyValue(VALUE) or ""))

    def GetTogglePattern(self) -> Any:
        if not self.GetPropertyValue(HAS_TOGGLE):
            return None
        return SimpleNamespace(ToggleState=self.GetPropertyValue(TOGGLE))

    def GetSelectionItemPattern(self) -> Any:
        if not self.GetPropertyValue(HAS_SELECTION):
            return None
        return SimpleNamespace(IsSelected=self.GetPropertyValue(SELECTED))

    def GetTextPattern(self) -> Any:
        return self.live().GetTextPattern()  # text is not a property, so it cannot be cached

    def GetChildren(self) -> list[_Cached]:
        array = self._element.GetCachedChildren()
        if not array:  # a null pointer: no children
            return []
        return [_Cached(self._auto, array.GetElement(i), self._hidden) for i in range(array.Length)]

    def live(self) -> Any:
        """A control for the same element, whose properties are read from the app each time."""
        kind = self.GetPropertyValue(CONTROL_TYPE)
        return self._auto.ControlConstructors[kind](element=self._element)


@dataclass(frozen=True)
class _Found:
    control: Any
    element: Element


def _collect(root: Any, deadline: float) -> tuple[list[_Found], bool]:
    """Every control worth showing, in reading order, and whether there is a Document with nothing in it."""
    found: list[_Found] = []
    empty_document = False

    def below(parent: Any, depth: int) -> list[tuple[Any, Any, int]]:
        return [(child, parent, depth) for child in reversed(parent.GetChildren())]

    stack = below(root, 1)  # not recursion: a page is deep
    while stack and len(found) < MAX_SEEN and time.monotonic() < deadline:
        control, parent, depth = stack.pop()
        try:
            if bool(control.IsPassword):  # INV-8: first, and nothing under it is visited either
                continue
            element = _describe(control, "")
            if element is not None and not _repeats(element, parent, found):
                found.append(_Found(control, element))
            children = below(control, depth + 1)
            if not children and _type_of(control) == "Document":
                empty_document = True
            if depth < MAX_DEPTH:
                stack += children
        except Exception:  # a control can vanish while we read it  # noqa: S112
            continue
    return found, empty_document


def _repeats(element: Element, parent: Any, found: list[_Found]) -> bool:
    """A Text that only says again what the control around it, or just before it, is called."""
    if element.type != "Text" or element.value is not None:
        return False
    before = found[-1].element if found else None
    if not element.name.strip() or (before and _says(before.name, before.type, element.name)):
        return True
    return _says(str(parent.Name), "", element.name)


def _says(other: str, kind: str, text: str) -> bool:
    """Whether ``other`` already carries ``text``. Two paragraphs must match whole; control names are cut."""
    if kind == "Text":
        return other == text
    return other[:MAX_VALUE] == text[:MAX_VALUE]


def _choose(found: list[_Found]) -> list[_Found]:
    """At most MAX_ELEMENTS, in reading order. The types take turns, so a long list of one (links, rows)
    cannot push out the few of another (the Send button), and Text comes after the controls."""
    if len(found) <= MAX_ELEMENTS:
        return found
    nth: Counter[str] = Counter()
    controls: list[tuple[bool, int, int]] = []  # not focused, turn, position
    texts: list[int] = []
    for index, item in enumerate(found):
        kind = item.element.type
        if kind == "Text" and not item.element.focused:
            texts.append(index)
        else:
            controls.append((not item.element.focused, nth[kind], index))
            nth[kind] += 1
    keep = [index for *_, index in sorted(controls)[: MAX_ELEMENTS - min(len(texts), TEXT_SHARE)]]
    keep += texts[: MAX_ELEMENTS - len(keep)]
    return [found[index] for index in sorted(keep)]


def _is_chromium(window: Any) -> bool:
    """Chrome, Edge and Electron windows. Chromium builds its tree only once a client has asked for it."""
    try:
        return str(window.ClassName).startswith("Chrome_WidgetWin")
    except Exception:
        return False


def _new_client(shared: Any) -> Any:
    """A UIA client of our own with a short time limit per call; the library's one if that cannot be made."""
    try:
        import comtypes.client

        uia = comtypes.client.CreateObject(CUIAUTOMATION8, interface=shared.UIAutomationCore.IUIAutomation2)
        uia.TransactionTimeout = TRANSACTION_MS
        return uia
    except Exception:
        return shared.IUIAutomation


class LiveUia:
    def __init__(self, auto: Any = None) -> None:
        if auto is None:
            import uiautomation as auto  # Windows-only, imported lazily so tests run anywhere
        self._auto = auto
        self._controls: dict[str, tuple[Any, Identity, str | None]] = {}  # control, identity, value then
        self._focus: Identity | None = None
        self._focus_value: str | None = None  # kept here only: Enter sends what is in the box
        self._observation = ""
        self._hwnd = 0
        self._enabled = True
        self._client: Any = None  # made on first use, on the thread that uses it

    def snapshot(self, hwnd: int, title: str, process: str) -> UiaSnapshot:
        self._controls, self._observation = {}, ""  # until this one is complete, nothing is bound to it
        root = self._auto.ControlFromHandle(hwnd)
        if root is None:
            raise LookupError("the target window is gone")
        corner = _corner(root)
        self._enabled = bool(root.IsEnabled)
        deadline = time.monotonic() + TIME_LIMIT
        warmed = time.monotonic() + WARMUP_LIMIT
        chromium = _is_chromium(root)
        while True:
            found, empty = self._look(hwnd, root, deadline)
            # No page yet: the first look at a new window can show the browser's own frame only.
            waiting = chromium and (empty or not any(f.element.type == "Document" for f in found))
            if not waiting or time.monotonic() + WARMUP_STEP >= warmed:
                break
            time.sleep(WARMUP_STEP)
        elements: list[Element] = []
        in_focus: list[str | None] = []  # what the focused box held in this look, the one the gate judges
        for item in _choose(found):
            try:
                eid = f"e{len(elements) + 1}"
                element = item.element.model_copy(update={"eid": eid})
                control = item.control.live() if isinstance(item.control, _Cached) else item.control
                identity = _identity(item.control, element, corner)
                whole = _value_of(item.control, element.type)  # kept here only, to notice any edit
            except Exception:  # a control can vanish while we read it  # noqa: S112
                continue
            elements.append(element)
            self._controls[eid] = (control, identity, whole)
            if element.focused:
                same = whole is None or "\u2026" in (element.value or "") or _short(whole) == element.value
                in_focus.append(whole if same else "")  # changed between two reads: Enter is refused
        self._focus = self._focused(corner)
        self._focus_value = in_focus[0] if in_focus else self._focused_value()
        self._hwnd, self._observation = hwnd, uuid.uuid4().hex
        return UiaSnapshot(
            id=self._observation,
            window=WindowInfo(hwnd=hwnd, title=title, process=process),
            elements=elements,
        )

    def _look(self, hwnd: int, root: Any, deadline: float) -> tuple[list[_Found], bool]:
        """One reading of the window: from a cache if that works, else control by control."""
        try:
            cached = self._cached(hwnd)
            if cached is not None:
                return _collect(cached, deadline)
        except Exception:  # an app or a Windows that will not do it: walk instead  # noqa: S110
            pass
        return _collect(root, max(deadline, time.monotonic() + 1.0))

    def _cached(self, hwnd: int) -> _Cached | None:
        """The window's whole control view, fetched with its properties in one call."""
        library = getattr(self._auto, "uiautomation", self._auto)  # the package hides the client class
        client = getattr(library, "_AutomationClient", None)
        if client is None:
            return None
        if self._client is None:
            self._client = _new_client(client.instance())
        uia = self._client
        request = uia.CreateCacheRequest()
        for property_id in CACHED:
            request.AddProperty(property_id)
        request.TreeScope = SCOPE_SUBTREE
        # INV-8: a cache request asks the same properties of every element it returns, so it cannot read
        # IsPassword before Name and Value. Instead the filter keeps password fields out of the result, so
        # their name and value are never asked for.
        password = uia.CreatePropertyCondition(IS_PASSWORD, True)
        request.TreeFilter = uia.CreateAndCondition(
            uia.ControlViewCondition, uia.CreateNotCondition(password)
        )

        def under_passwords(window: Any) -> set[tuple[int, ...]]:
            found: set[tuple[int, ...]] = set()
            fields = window.FindAll(SCOPE_SUBTREE, password)
            for i in range(fields.Length if fields else 0):
                inside = fields.GetElement(i).FindAll(SCOPE_DESCENDANTS, uia.CreateTrueCondition())
                for j in range(inside.Length if inside else 0):
                    found.add(tuple(inside.GetElement(j).GetRuntimeId()))
            return found

        # Before and after the read: a field that is replaced in between is in one of the two lists.
        hidden = under_passwords(uia.ElementFromHandle(hwnd))
        element = uia.ElementFromHandleBuildCache(hwnd, request)
        hidden |= under_passwords(element)
        return _Cached(library, element, frozenset(hidden))

    def _focused_value(self) -> str | None:
        try:
            control = self._auto.GetFocusedControl()
            if control is None or bool(control.IsPassword):
                return None
            return _value_of(control, _type_of(control))
        except Exception:
            return None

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
            if str(command.args.get("keys", "")).replace(" ", "").lower() == "enter":
                if self._focused_value() != self._focus_value:  # an address the browser completed, say
                    raise ScreenChanged("the text in the box changed since I looked")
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

    def runtime_id(self, eid: str) -> tuple[int, ...] | None:
        """UIA's id for a control of the last snapshot, to find it again from another thread."""
        try:
            return tuple(self._controls[eid][0].GetRuntimeId()) or None
        except Exception:
            return None

    def focus_is_password(self) -> bool:
        focused = self._auto.GetFocusedControl()
        if focused is None:
            raise LookupError("nothing has keyboard focus")
        return bool(focused.IsPassword)
