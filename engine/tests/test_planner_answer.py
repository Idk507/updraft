"""How the planner's words reach the screen."""

import json

from updraft import planner


def test_an_answer_keeps_its_line_breaks() -> None:
    answer = "You have 12 GB free.\n\n- Docker: 45 GB\n- WSL: 29 GB"
    step = planner.parse(json.dumps({"kind": "done", "say": answer}), "c1")
    assert step.say == answer


def test_a_step_description_stays_on_one_line() -> None:
    raw = {"kind": "make_folder", "path": "demo", "say": "Creating\nthe   folder"}
    assert planner.parse(json.dumps(raw), "c1").say == "Creating the folder"


def test_a_drag_names_its_source_and_destination() -> None:
    command = planner.parse('{"kind":"drag","target":"e1","to":"e2","say":"Moving it"}', "c1").command
    assert (command.kind, command.target, command.args) == ("drag", "e1", {"to": "e2"})


def test_the_planner_is_told_how_to_drag() -> None:
    assert '"kind":"drag"' in planner.SYSTEM
