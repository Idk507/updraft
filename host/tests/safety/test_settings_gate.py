"""Nothing runs while Settings (the API key and the mode) is open, and Settings waits for a running task."""

from types import SimpleNamespace
from typing import Any

import pytest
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
    host: Any = SimpleNamespace(settings=object(), voice=voice)
    Controller.on_talk_key(host)
    assert not pressed
    host.settings = None
    Controller.on_talk_key(host)
    assert pressed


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
