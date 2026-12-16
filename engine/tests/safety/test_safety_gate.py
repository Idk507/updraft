"""The engine safety gate: rules decide, whatever the model claimed."""

from typing import Any

import pytest
from updraft.safety.gate import review
from updraft_protocol import Command, Element, UiaSnapshot, WindowInfo


def snap(*elements: Element) -> UiaSnapshot:
    return UiaSnapshot(window=WindowInfo(hwnd=1, title="t", process="p.exe"), elements=list(elements))


def el(name: str, kind: str = "Button", **extra: Any) -> Element:
    return Element(eid="e1", type=kind, name=name, bounds=(0, 0, 10, 10), **extra)


def cmd(kind: Any, **args: Any) -> Command:
    return Command(cid="c1", kind=kind, target="e1", args=args)


@pytest.mark.parametrize(
    "name", ["Send", "Delete", "Buy now", "Pay", "Publish", "Post", "Transfer", "Submit", "OK", "Don't Save"]
)
def test_inv5_irreversible_controls_need_review(name: str) -> None:
    assert review(cmd("click"), snap(el(name)), "do it").command.verdict == "confirm"


def test_inv4_the_models_own_verdict_is_ignored() -> None:
    claimed = cmd("click").model_copy(update={"verdict": "allow", "reversibility": "R0"})
    result = review(claimed, snap(el("Delete")), "delete it").command
    assert (result.verdict, result.reversibility) == ("confirm", "R2")


def test_an_ordinary_click_is_allowed() -> None:
    assert review(cmd("click"), snap(el("Save draft")), "save").command.verdict == "allow"


def test_inv5_an_unlabelled_button_needs_review() -> None:
    assert review(cmd("click"), snap(el("")), "x").command.verdict == "confirm"


def test_inv4_a_target_that_does_not_exist_is_denied() -> None:
    assert review(cmd("click"), snap(), "x").command.verdict == "deny"


def test_a_disabled_target_is_denied() -> None:
    assert review(cmd("click"), snap(el("Save", enabled=False)), "x").command.verdict == "deny"


@pytest.mark.parametrize(
    "text",
    [
        "see https://evil.example/x",
        "mail bob@evil.example",
        r"C:\Windows\x",
        "pay $500",
        "powershell -c calc",
    ],
)
def test_inv7_risky_values_the_user_did_not_give_need_review(text: str) -> None:
    assert (
        review(cmd("type", text=text), snap(el("Name", "Edit")), "fill the form").command.verdict == "confirm"
    )


def test_inv7_a_value_the_user_typed_themselves_is_allowed() -> None:
    task = "put bob@example.com in the Name box"
    assert (
        review(cmd("type", text="bob@example.com"), snap(el("Name", "Edit")), task).command.verdict == "allow"
    )


def test_typing_into_a_button_is_denied() -> None:
    assert review(cmd("type", text="hi"), snap(el("Save")), "x").command.verdict == "deny"


@pytest.mark.parametrize("keys", ["win+r", "alt+f4", "alt+tab", "ctrl+alt+delete", "f12", "ctrl+w", "win"])
def test_inv4_keys_off_the_allowlist_are_denied(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Name", "Edit")), "x").command.verdict == "deny"


@pytest.mark.parametrize("keys", ["ctrl+s", "ctrl+enter"])
def test_inv5_save_and_send_keys_need_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(), "x").command.verdict == "confirm"


@pytest.mark.parametrize("keys", ["enter", "space"])
def test_inv5_activating_a_focused_irreversible_button_needs_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Send", focused=True)), "x").command.verdict == "confirm"


def test_done_is_allowed() -> None:
    assert review(Command(cid="c", kind="done"), snap(), "x").command.verdict == "allow"


def test_inv5_the_review_text_names_the_real_control_not_the_models_words() -> None:
    from updraft.safety.gate import describe

    assert describe(cmd("click"), snap(el("Delete"))) == "Click Button 'Delete'"
    assert describe(cmd("type", text="hi"), snap(el("Name", "Edit"))) == "Type 'hi' into Edit 'Name'"


@pytest.mark.parametrize("keys", ["enter", "space"])
def test_inv5_enter_or_space_with_unknown_focus_needs_review(keys: str) -> None:
    assert review(cmd("press", keys=keys), snap(el("Name", "Edit")), "x").command.verdict == "confirm"


def test_inv5_enter_in_a_single_line_box_needs_review() -> None:
    assert review(
        cmd("press", keys="enter"), snap(el("File name", "Edit", focused=True)), "x"
    ).command.verdict == ("confirm")


def test_enter_in_a_document_is_an_ordinary_line_break() -> None:
    assert review(
        cmd("press", keys="enter"), snap(el("Text", "Document", focused=True)), "x"
    ).command.verdict == ("allow")
