"""Round-trip tests for protocol v1 message models."""

from pathlib import Path

import pytest
import updraft_protocol as p

WINDOW = p.WindowInfo(hwnd=5, title="Updraft Fixture", process="python.exe")
BODIES = [
    p.SessionStart(session_id="s1", mode="drive"),
    p.TextInput(text="click Save"),
    p.UiaSnapshot(
        id="look-1",
        window=WINDOW,
        elements=[p.Element(eid="e1", type="Button", name="Save", bounds=(1, 2, 3, 4))],
        unsure=["click Button `Send`"],
    ),
    p.Actions(
        batch_id="b1",
        commands=[p.Command(cid="c1", kind="click", target="e1", observation="look-1", verdict="allow")],
    ),
    p.ActionResult(ref="c1", status="ok"),
    p.UserInterrupt(kind="esc_esc", state="stopped"),
    p.ConfirmRequest(ref="c1", summary="Click Delete"),
    p.ConfirmReply(ref="c1", decision="timeout"),
    p.Say(text="done"),
    p.State(state="Planning"),
    p.ErrorMsg(code="x", message="y"),
]


@pytest.mark.parametrize("body", BODIES, ids=lambda b: b.type_name)
def test_round_trip(body: p.messages.Body) -> None:
    assert p.decode(p.encode(body)) == body


def test_inv4_a_command_without_a_verdict_is_denied_by_default() -> None:
    command = p.Command(cid="c", kind="click")
    assert command.verdict == "deny" and command.reversibility == "R2"


def test_a_peer_without_observation_ids_still_parses_and_names_no_look() -> None:
    old = p.decode(
        '{"type": "actions", "id": "1", "ts": 0, "data": {"batch_id": "b", "commands": '
        '[{"cid": "c", "kind": "click", "target": "e1"}]}}'
    )
    assert isinstance(old, p.Actions) and old.commands[0].observation == ""


def test_the_snapshot_fixture_parses_and_round_trips() -> None:
    fixture = Path(__file__).resolve().parents[2] / "docs" / "protocol" / "fixtures" / "uia.snapshot.json"
    body = p.decode(fixture.read_bytes())
    assert isinstance(body, p.UiaSnapshot) and body.unsure == ["click Button `Send`"]
    assert p.decode(p.encode(body)) == body


def test_a_peer_without_the_unsure_list_still_parses() -> None:
    old = p.decode(
        '{"type": "uia.snapshot", "id": "1", "ts": 0, "data": {"window": '
        '{"hwnd": 0, "title": "", "process": ""}, "elements": []}}'
    )
    assert isinstance(old, p.UiaSnapshot) and old.unsure == []


def test_unknown_type_is_rejected() -> None:
    with pytest.raises(ValueError):
        p.decode('{"type": "nope", "id": "1", "ts": 0, "data": {}}')


def test_a_find_files_command_round_trips() -> None:
    command = p.Command(cid="c1", kind="find_files", args={"name": "resume", "kind": "pdf", "days": 7})
    body = p.Actions(batch_id="b1", commands=[command])
    assert p.decode(p.encode(body)) == body
