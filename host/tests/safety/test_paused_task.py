"""Words about Updraft itself do not replace a paused task in the host (the engine has the same test)."""

# The Controller's own methods run on a stand-in, as in test_observation, which mypy cannot follow.
# mypy: disable-error-code="misc, attr-defined, assignment"

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_observation as seen
from updraft_host.__main__ import Controller

pytestmark = pytest.mark.safety
later = seen.later
host = seen.host


class Typing(seen.Host):
    on_task = Controller.on_task
    memory_facts = Controller.memory_facts

    def ensure_bar(self) -> bool:
        return True

    def begin(self, *args: Any, **kwargs: Any) -> None:
        pass


@pytest.fixture
def typing(tmp_path: Path, later: list[Any], host: seen.Host) -> Typing:
    (tmp_path / "updraft-memory.md").write_text("- my sister is Asha\n", encoding="utf-8")
    made = Typing(tmp_path / "audit", seen.Desktop(), later)
    made.running, made.settings, made.target = False, None, None
    made.task, made.tainted = "fill in the form", True  # paused, after reading outside text
    made.args = SimpleNamespace(mode="drive")
    made.shell.is_blocked = False
    made.shell.release_bar_focus = lambda: None
    made.readout = SimpleNamespace(stop=lambda: None, new_task=lambda: None)
    made.voice = SimpleNamespace(cancel=lambda: None)
    return made


@pytest.mark.parametrize("words", ["remember my lunch is at 1", "forget my sister", "what time is it?"])
def test_inv7_the_paused_task_and_what_it_read_are_kept(typing: Typing, words: str) -> None:
    typing.on_task(words)
    typing.on_task("continue")
    assert typing.task == "fill in the form" and typing.tainted


@pytest.mark.parametrize("words", ["forget this wifi network", "remember to email Bob"])
def test_words_that_are_a_task_still_replace_it(typing: Typing, words: str) -> None:
    typing.on_task(words)
    assert typing.task == words and not typing.tainted
