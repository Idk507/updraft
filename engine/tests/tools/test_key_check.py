"""The key check, against a mocked transport. No network."""

from pathlib import Path

import httpx
import pytest
from updraft.tools import key_check

CONFIG = Path(__file__).resolve().parents[2] / "config.toml"


def run(monkeypatch: pytest.MonkeyPatch, *answers: int | Exception) -> int:
    queue = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={})

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-placeholder-for-tests")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return key_check.check(CONFIG, client)


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ((200,), key_check.OK),
        ((429,), key_check.OK),
        ((401,), key_check.REJECTED),
        ((401, 200), key_check.REJECTED),
        ((403, 403, 403), key_check.REJECTED),
        ((403, 200), key_check.OK),
        ((403, 500, 500), key_check.REJECTED),
        ((404, 200), key_check.OK),
        ((500, 500, 500), key_check.UNSURE),
        ((httpx.ConnectError("x"),) * 3, key_check.OFFLINE),
    ],
)
def test_what_each_answer_means(
    monkeypatch: pytest.MonkeyPatch, answers: tuple[int | Exception, ...], expected: int
) -> None:
    assert run(monkeypatch, *answers) == expected


def test_no_key_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        assert key_check.check(CONFIG, client) == key_check.REJECTED
