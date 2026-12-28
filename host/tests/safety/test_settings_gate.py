"""Nothing runs while Settings (the API key and the mode) is open, and Settings waits for a running task."""

from types import SimpleNamespace
from typing import Any

import pytest
import updraft_protocol as p
from updraft_host.__main__ import Controller


@pytest.mark.safety
def test_inv1_no_task_starts_while_settings_is_open() -> None:
    said: list[str] = []
    host: Any = SimpleNamespace(running=False, settings=object(), message=said.append, run_id=7)
    Controller.on_task(host, "delete everything", source="voice")
    assert said == ["Close Settings first."]
    assert host.run_id == 7 and not host.running


@pytest.mark.safety
def test_inv1_the_talk_key_does_not_record_while_settings_is_open() -> None:
    pressed: list[bool] = []
    voice = SimpleNamespace(on_press=lambda: pressed.append(True))
    paused: list[str] = []
    host: Any = SimpleNamespace(
        settings=object(),
        voice=voice,
        running=False,
        readout=SimpleNamespace(stop=lambda: None),
        on_guard_paused=lambda why: paused.append(why),
    )
    Controller.on_talk_key(host)
    assert not pressed
    host.settings = None
    Controller.on_talk_key(host)
    assert pressed and not paused


@pytest.mark.safety
def test_adr0012_the_talk_keys_still_pause_a_running_task() -> None:
    paused: list[str] = []
    host: Any = SimpleNamespace(
        settings=None,
        voice=SimpleNamespace(on_press=lambda: None),
        readout=SimpleNamespace(stop=lambda: None),
        running=True,
        on_guard_paused=lambda why: paused.append(why),
    )
    Controller.on_talk_key(host)
    assert paused == ["keyboard"]


@pytest.mark.safety
@pytest.mark.parametrize(
    ("running", "starting", "review"), [(True, False, False), (False, True, False), (False, False, True)]
)
def test_inv1_settings_refused_while_a_task_is_under_way(running: bool, starting: bool, review: bool) -> None:
    said: list[str] = []
    host: Any = SimpleNamespace(
        running=running,
        starting=starting,
        review_pending=lambda: review,
        ensure_bar=lambda: True,
        message=said.append,
        settings=None,
    )
    Controller.open_settings(host)
    assert host.settings is None
    assert said == ["Stop the current task first, then open Settings."]


@pytest.mark.safety
def test_inv2_quit_stops_a_running_task_before_exiting() -> None:
    order: list[str] = []
    host: Any = SimpleNamespace(
        running=True,
        interrupt=lambda kind, text: order.append("interrupt"),
        app=SimpleNamespace(exit=lambda code: order.append("exit")),
    )
    Controller.quit(host)
    assert order == ["interrupt", "exit"]


@pytest.mark.safety
def test_inv2_a_click_waiting_for_the_users_hands_is_dropped_after_stop() -> None:
    armed: list[bool] = []
    host: Any = SimpleNamespace(
        run_id=8,
        running=False,
        guard=SimpleNamespace(arm=lambda: armed.append(True)),
        interrupt=lambda *a: None,
    )
    click = p.Command(cid="c1", kind="click", args={}, target="e1")
    Controller.execute(host, click, run_id=7)  # a retry from before Stop
    Controller.execute(host, click, run_id=8)  # same run, but the task is no longer running
    assert not armed
