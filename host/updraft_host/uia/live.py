"""Live UI Automation snapshots of the target window, for planning and for re-checking a control.

COM note for the reader: UI Automation objects belong to the thread that created them, so a ``LiveUia``
is created and used on one thread only (the host's worker thread).

INV-8: ``IsPassword`` is read before anything else about a control. A password field is left out
entirely: not its name, not its value, not its existence.
"""

from __future__ import annotations

from typing import Any

from updraft_protocol import Element, UiaSnapshot, WindowInfo

KEEP = {
    "Button", "Edit", "Document", "CheckBox", "RadioButton", "ComboBox", "Spinner", "Slider",
    "ListItem", "TreeItem", "TabItem", "MenuItem", "Hyperlink", "Text",
}  # fmt: skip
MAX_ELEMENTS = 150
MAX_DEPTH = 12
MAX_VALUE = 200


def _type_of(control: Any) -> str:
    return str(control.ControlTypeName).removesuffix("Control")


def _value_of(control: Any, kind: str) -> str | None:
    try:
        if kind in {"Edit", "Document", "ComboBox", "Spinner"}:
            pattern = control.GetValuePattern()
            if pattern is None and kind == "Document":
                text = control.GetTextPattern()
                return None if text is None else str(text.DocumentRange.GetText(MAX_VALUE))
            return None if pattern is None else str(pattern.Value)[:MAX_VALUE]
        if kind == "CheckBox":
            pattern = control.GetTogglePattern()
            return None if pattern is None else ("checked" if pattern.ToggleState else "unchecked")
        if kind == "RadioButton":
            pattern = control.GetSelectionItemPattern()
            return None if pattern is None else ("selected" if pattern.IsSelected else "not selected")
    except Exception:
        return None
    return None


def _describe(control: Any, eid: str) -> Element | None:
    if bool(control.IsPassword):
        return None
    kind = _type_of(control)
    if kind not in KEEP or bool(control.IsOffscreen):
        return None
    rect = control.BoundingRectangle
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    name = str(control.Name)[:MAX_VALUE]
    value = _value_of(control, kind)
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
        self._controls: dict[str, tuple[Any, str, str]] = {}

    def snapshot(self, hwnd: int, title: str, process: str) -> UiaSnapshot:
        root = self._auto.ControlFromHandle(hwnd)
        if root is None:
            raise LookupError("the target window is gone")
        self._controls = {}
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
                except Exception:  # a control can vanish while we read it  # noqa: S112
                    continue
                if element is not None:
                    elements.append(element)
                    self._controls[element.eid] = (child, element.type, element.name)
                visit(child, depth + 1)

        visit(root, 1)
        return UiaSnapshot(window=WindowInfo(hwnd=hwnd, title=title, process=process), elements=elements)

    def resolve(self, eid: str | None) -> Element | None:
        """The control as it is NOW, or None if it is gone, hidden, disabled or has become something else.
        The safety verdict was given for a control with this type and name, so both must still match."""
        entry = self._controls.get(eid or "")
        if entry is None:
            return None
        control, kind, name = entry
        try:
            element = _describe(control, eid or "")
        except Exception:
            return None
        if element is None or not element.enabled or (element.type, element.name) != (kind, name):
            return None
        return element

    def focus_is_password(self) -> bool:
        focused = self._auto.GetFocusedControl()
        if focused is None:
            raise LookupError("nothing has keyboard focus")
        return bool(focused.IsPassword)
