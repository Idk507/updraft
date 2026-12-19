"""The saved places of the orb and the panel are an editable file: nothing in it may crash us."""

from pathlib import Path

import pytest
from updraft_host.ui.state import UiState


@pytest.mark.safety
@pytest.mark.parametrize(
    "text",
    [
        '{"orb": {"edge": "left", "along": 1' + "0" * 400 + "}}",
        '{"panel": {"x": ' + "9" * 400 + ', "y": 1}}',
        "[" * 5000,
        '{"orb": {"edge": "left", "along": 0.5, "screen": "' + "x" * 100_000 + '"}}',
    ],
)
def test_a_hostile_ui_file_is_ignored(text: str, tmp_path: Path) -> None:
    path = tmp_path / "ui.json"
    path.write_text(text, encoding="utf-8")
    state = UiState.load(path)
    assert state.panel is None or abs(state.panel.x) < 1e7
