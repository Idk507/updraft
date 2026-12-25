"""What a snapshot of a large window keeps: deep pages, the element budget, the cache read and its limits."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host.uia import live
from updraft_host.uia.live import LiveUia, ScreenChanged

PID, HWND = 41, 100


class Control:
    def __init__(
        self, kind: str, name: str = "", *, value: str | None = None, children: list[Any] | None = None
    ) -> None:
        self.ControlTypeName, self.Name, self.AutomationId = f"{kind}Control", name, ""
        self.BoundingRectangle = SimpleNamespace(left=10, top=10, right=90, bottom=30)
        self.IsPassword, self.IsOffscreen, self.IsEnabled, self.HasKeyboardFocus = False, False, True, False
        self.value = value
        self.children = children or []

    def GetChildren(self) -> list[Any]:
        return self.children

    def GetValuePattern(self) -> Any:
        return None if self.value is None else SimpleNamespace(Value=self.value)

    def GetTextPattern(self) -> None:
        return None


class Secret:
    """A password field: reading anything but IsPassword fails the test."""

    IsPassword = True

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"read {name} of a password field")


def look(window: Control) -> list[p.Element]:
    auto = SimpleNamespace(ControlFromHandle=lambda _: window, GetFocusedControl=lambda: None)
    return LiveUia(auto).snapshot(HWND, "App", "app.exe").elements


def names(elements: list[p.Element]) -> list[str]:
    return [e.name for e in elements]


@pytest.mark.safety
def test_inv8_a_password_field_and_everything_under_it_is_left_out() -> None:
    window = Control("Window", children=[Control("Group", children=[Secret(), Control("Button", "Send")])])
    assert names(look(window)) == ["Send"]


def test_a_control_deep_inside_a_web_page_is_found() -> None:
    inner: Control = Control("Edit", "Subject", value="")
    for _ in range(45):
        inner = Control("Group", children=[inner])
    assert names(look(Control("Window", children=[inner]))) == ["Subject"]


def test_long_lists_and_text_do_not_crowd_out_the_controls() -> None:
    links = [Control("Hyperlink", f"link {i}") for i in range(500)]
    texts = [Control("Text", f"text {i}") for i in range(400)]
    form = [Control("Edit", "To"), Control("Document", "Body"), Control("Button", "Send")]
    elements = look(Control("Window", children=[*links, *texts, *form]))
    found = names(elements)
    assert len(found) == live.MAX_ELEMENTS
    assert found[-3:] == ["To", "Body", "Send"]  # reading order, though they come after 900 others
    assert sum(e.type == "Text" for e in elements) == live.TEXT_SHARE
    assert found[:2] == ["link 0", "link 1"]
    assert [e.eid for e in elements] == [f"e{i}" for i in range(1, live.MAX_ELEMENTS + 1)]


def test_text_that_only_repeats_the_control_around_or_before_it_is_skipped() -> None:
    window = Control(
        "Window",
        children=[
            Control("Button", "Send", children=[Control("Text", "Send")]),
            Control("Hyperlink", "Help"),
            Control("Text", "Help"),
            Control("Group", "Inbox", children=[Control("Text", "Inbox"), Control("Text", "3 unread")]),
            Control("Text", "  "),
        ],
    )
    assert names(look(window)) == ["Send", "Help", "3 unread"]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Page(Control):
    """A Document that Chromium has filled in only by the given look."""

    def __init__(self, filled_at: int) -> None:
        super().__init__("Document", "Mail")
        self.looks, self.filled_at = 0, filled_at

    def GetChildren(self) -> list[Any]:
        self.looks += 1
        return [Control("Button", "Send")] if self.looks >= self.filled_at else []


def browser(page: Control) -> Control:
    window = Control("Window", children=[page])
    window.ClassName = "Chrome_WidgetWin_1"  # type: ignore[attr-defined]
    return window


def test_an_empty_chromium_page_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "time", Clock())
    assert names(look(browser(Page(filled_at=3)))) == ["Mail", "Send"]


def test_waiting_for_a_chromium_page_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(live, "time", clock)
    assert names(look(browser(Page(filled_at=10_000)))) == ["Mail"]
    assert clock.now <= live.WARMUP_LIMIT


def test_an_empty_document_outside_chromium_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(live, "time", clock)
    look(Control("Window", children=[Control("Document", "Untitled")]))
    assert clock.now == 0


def test_a_slow_window_does_not_hold_the_walk_past_its_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(live, "time", clock)

    class Slow(Control):
        def GetChildren(self) -> list[Any]:
            clock.now += 1
            return [Slow("Button", "next")]

    assert len(look(Slow("Window"))) <= live.TIME_LIMIT + 1


class Array:
    def __init__(self, items: list[Any]) -> None:
        self.items, self.Length = items, len(items)

    def GetElement(self, index: int) -> Any:
        return self.items[index]


class Node:
    """An IUIAutomationElement with its cache filled."""

    count = 0

    def __init__(
        self, kind: str, name: str = "", *, password: bool = False, children: list[Node] | None = None,
        value: str | None = None,
    ) -> None:  # fmt: skip
        Node.count += 1
        self.kind, self.name, self.password, self.value = kind, name, password, value
        self.runtime_id = (42, Node.count)
        self.children = children or []
        self.CachedBoundingRectangle = SimpleNamespace(left=10, top=10, right=90, bottom=30)
        self.asked: list[int] = []

    def GetCachedPropertyValue(self, property_id: int) -> Any:
        self.asked.append(property_id)
        return {
            live.RUNTIME_ID: self.runtime_id, live.CONTROL_TYPE: self.kind, live.NAME: self.name,
            live.IS_PASSWORD: self.password, live.ENABLED: True, live.HAS_VALUE: self.value is not None,
            live.VALUE: self.value,
        }.get(property_id, "")  # fmt: skip

    def GetCachedChildren(self) -> Any:
        return Array(self.children) if self.children else None

    def walk(self) -> list[Node]:
        return [self, *(n for child in self.children for n in child.walk())]

    def GetRuntimeId(self) -> tuple[int, int]:
        return self.runtime_id

    def FindAll(self, scope: int, condition: str) -> Array:
        if condition == "password":
            return Array([n for n in self.walk() if n.password])
        return Array(self.walk()[1:])


class Uia:
    ControlViewCondition = "control view"

    def __init__(self, tree: Node) -> None:
        self.tree, self.properties = tree, []
        self.request: Any = None

    def CreateCacheRequest(self) -> Any:
        return SimpleNamespace(AddProperty=self.properties.append)

    def CreatePropertyCondition(self, property_id: int, value: bool) -> str:
        assert (property_id, value) == (live.IS_PASSWORD, True)
        return "password"

    def CreateNotCondition(self, condition: str) -> str:
        return f"not {condition}"

    def CreateAndCondition(self, first: str, second: str) -> str:
        return f"{first} and {second}"

    def CreateTrueCondition(self) -> str:
        return "true"

    def ElementFromHandle(self, hwnd: int) -> Node:
        return self.tree

    def ElementFromHandleBuildCache(self, hwnd: int, request: Any) -> Node:
        self.request = request
        return self.tree


def cached_desktop(tree: Node, window: Control, controls: dict[Node, Control]) -> tuple[Any, Uia]:
    uia = Uia(tree)
    constructor = {kind: lambda element: controls[element] for kind in ("Button", "Edit", "Window")}
    library = SimpleNamespace(
        _AutomationClient=SimpleNamespace(instance=lambda: SimpleNamespace(IUIAutomation=uia)),
        ControlTypeNames={k: f"{k}Control" for k in constructor},
        ControlConstructors=constructor,
    )
    auto = SimpleNamespace(
        uiautomation=library, ControlFromHandle=lambda _: window, GetFocusedControl=lambda: None
    )
    return auto, uia


@pytest.mark.safety
def test_inv8_the_cache_read_filters_passwords_out_and_drops_what_is_under_them() -> None:
    mask = Node("Edit", "mask")
    secret = Node("Edit", "Secret", password=True, value="hunter2")
    send = Node("Button", "Send")
    # as a filtered view returns it: the password field is gone and what was under it has moved up
    tree = Node("Window", children=[mask, send])
    auto, uia = cached_desktop(tree, Control("Window"), {send: Control("Button", "Send")})
    tree.FindAll = lambda scope, condition: Array([secret])  # type: ignore[method-assign]
    secret.children = [mask]

    elements = LiveUia(auto).snapshot(HWND, "App", "app.exe").elements

    assert names(elements) == ["Send"]
    assert uia.request.TreeFilter == "control view and not password"
    assert live.NAME not in mask.asked and live.VALUE not in mask.asked


@pytest.mark.safety
def test_inv4_a_cached_look_is_rechecked_against_the_live_control() -> None:
    field = Node("Edit", "To", value="old")
    control = Control("Edit", "To", value="old")
    window = Control("Window")  # no children: everything seen came from the cache
    auto, _ = cached_desktop(Node("Window", children=[field]), window, {field: control})
    uia = LiveUia(auto)
    snap = uia.snapshot(HWND, "App", "app.exe")
    command = p.Command(
        cid="c1", kind="type", args={"clear": True}, target="e1", verdict="allow", observation=snap.id
    )
    owner = {HWND: PID}.get
    assert uia.recheck(command, PID, None, owner) is not None
    control.value = "changed since"
    with pytest.raises(ScreenChanged, match="text in that box changed"):
        uia.recheck(command, PID, None, owner)


def test_a_failed_cache_read_falls_back_to_the_walk() -> None:
    window = Control("Window", children=[Control("Button", "Send")])
    auto, uia = cached_desktop(Node("Window"), window, {})

    def refuse(hwnd: int, request: Any) -> Node:
        raise OSError("timed out")

    uia.ElementFromHandleBuildCache = refuse  # type: ignore[method-assign]
    assert names(LiveUia(auto).snapshot(HWND, "App", "app.exe").elements) == ["Send"]


@pytest.mark.safety
def test_inv7_enter_is_refused_when_the_text_changed_after_the_look() -> None:
    box = Control("Edit", "Address", value="github.com")
    window = Control("Window", children=[box])
    uia = LiveUia(SimpleNamespace(ControlFromHandle=lambda _: window, GetFocusedControl=lambda: box))
    snap = uia.snapshot(HWND, "App", "chrome.exe")
    enter = p.Command(cid="c", kind="press", args={"keys": "enter"}, observation=snap.id)
    assert uia.recheck(enter, PID, None, lambda _: PID) is None
    box.value = "github.com/evil"
    with pytest.raises(ScreenChanged, match="text in the box changed"):
        uia.recheck(enter, PID, None, lambda _: PID)


@pytest.mark.safety
@pytest.mark.parametrize("keys", ["enter", "En ter"])
def test_inv7_enter_is_bound_to_the_text_the_gate_saw(keys: str) -> None:
    box = Control("Edit", "Address", value="github.com")
    box.HasKeyboardFocus = True
    window = Control("Window", children=[box])

    def focused() -> Control:  # the browser completes the address after the elements were read
        box.value = "github.com/evil"
        return box

    uia = LiveUia(SimpleNamespace(ControlFromHandle=lambda _: window, GetFocusedControl=focused))
    snap = uia.snapshot(HWND, "App", "chrome.exe")
    assert snap.elements[0].value == "github.com"
    enter = p.Command(cid="c", kind="press", args={"keys": keys}, observation=snap.id)
    with pytest.raises(ScreenChanged, match="text in the box changed"):
        uia.recheck(enter, PID, None, lambda _: PID)
