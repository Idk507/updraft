"""Bad or missing model answers: cooldowns, cut-off answers, reasoning tags, crashes. No network."""

import asyncio
import json
from typing import Any

import httpx
import pytest
import updraft_protocol as p
from updraft import planner
from updraft.providers import nim
from updraft.providers.nim import Lane, NimClient, ProviderError
from updraft.server import Session

GOOD = '{"kind":"done","say":"ok"}'
EMPTY = p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])


def client_for(answers: dict[str, list[tuple[int, str, str]]], asked: list[str]) -> NimClient:
    """Each model gives its (status, content, finish_reason) answers in turn, repeating the last."""

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        asked.append(model)
        queue = answers[model]
        status, content, finish = queue.pop(0) if len(queue) > 1 else queue[0]
        choice = {"message": {"content": content}, "finish_reason": finish}
        return httpx.Response(status, json={"choices": [choice]})

    lane = Lane("http://x", "K", tuple(answers), max_tokens=10, temperature=0.0, timeout_s=1.0)
    return NimClient(lane, env={"K": "k"}, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize(
    ("status", "cooldown"), [(429, nim.BUSY_FOR_S), (500, nim.SLOW_FOR_S), (503, nim.SLOW_FOR_S)]
)
async def test_a_busy_or_broken_model_is_tried_last_for_a_while(
    monkeypatch: pytest.MonkeyPatch, status: int, cooldown: float
) -> None:
    assert nim.BUSY_FOR_S < nim.SLOW_FOR_S
    now = [1000.0]
    monkeypatch.setattr("updraft.providers.nim.time.monotonic", lambda: now[0])
    asked: list[str] = []
    client = client_for({"a": [(status, "", "stop")], "b": [(200, GOOD, "stop")]}, asked)
    await client.complete([])
    now[0] += cooldown - 1
    await client.complete([])
    assert asked == ["a", "b", "b"]
    now[0] += 2
    await client.complete([])
    assert asked[3:] == ["a", "b"]


async def test_a_cut_off_answer_moves_to_the_next_model() -> None:
    asked: list[str] = []
    client = client_for({"a": [(200, '{"kind":', "length")], "b": [(200, GOOD, "stop")]}, asked)
    assert await client.complete([]) == GOOD
    assert asked == ["a", "b"]


async def test_the_retry_skips_the_model_that_answered_badly() -> None:
    asked: list[str] = []
    client = client_for({"a": [(200, "nonsense", "stop")], "b": [(200, GOOD, "stop")]}, asked)
    step = await planner.next_step(client, "t", [], EMPTY, "c1")
    assert step.command.kind == "done"
    assert asked == ["a", "b"]


async def test_the_retry_asks_the_skipped_model_when_no_other_answers() -> None:
    asked: list[str] = []
    answers = {"a": [(500, "", "stop")], "b": [(200, "nonsense", "stop"), (200, GOOD, "stop")]}
    step = await planner.next_step(client_for(answers, asked), "t", [], EMPTY, "c1")
    assert step.command.kind == "done"
    assert asked == ["a", "b", "a", "b"]


async def test_the_retry_uses_the_only_model_again() -> None:
    asked: list[str] = []
    client = client_for({"a": [(200, "nonsense", "stop"), (200, GOOD, "stop")]}, asked)
    await planner.next_step(client, "t", [], EMPTY, "c1")
    assert asked == ["a", "a"]


@pytest.mark.parametrize(
    "answer",
    [
        'I could {"kind":"shell","command":"x"} here.</think>' + GOOD,
        "use {braces}\n</think>\n" + GOOD,
        '<think>{"kind":"press","keys":"enter"}</think>' + GOOD,
        '<think>a</think> more {"kind":"press","keys":"enter"}</think>' + GOOD,
    ],
)
def test_reasoning_before_the_answer_is_dropped(answer: str) -> None:
    assert planner.parse(answer, "c1").command.kind == "done"


@pytest.mark.parametrize(
    "answer",
    [
        '<think>maybe {"kind":"press","keys":"enter"}',
        GOOD + "<think>",
        "x</think><think>" + GOOD,
    ],
)
def test_an_unclosed_think_is_an_error(answer: str) -> None:
    with pytest.raises(planner.PlanError):
        planner.parse(answer, "c1")


def test_a_broken_answer_does_not_yield_an_object_nested_in_it() -> None:
    with pytest.raises(planner.PlanError):
        planner.parse('{"kind":"done", oops, "x":{"kind":"press","keys":"enter"}}', "c1")


@pytest.mark.parametrize("content", ["a </think> b", "<think>", "<think>x</think>"])
def test_a_tag_inside_file_content_is_kept(content: str) -> None:
    raw = json.dumps({"kind": "write_file", "path": "a.txt", "content": content})
    for answer in (raw, "<think>hm</think>" + raw, "hm</think>" + raw):
        assert planner.parse(answer, "c1").command.args["content"] == content


def test_a_huge_scroll_amount_is_a_plan_error() -> None:
    with pytest.raises(planner.PlanError):
        planner.parse('{"kind":"scroll","target":"e1","amount":1e999}', "c1")


def test_lone_surrogates_are_cleaned_from_say() -> None:
    step = planner.parse(r'{"kind":"done","say":"Done \ud83d\ude00 \ud83d"}', "c1")
    assert step.say == "Done \U0001f600 \ufffd"


@pytest.mark.parametrize(
    "answer",
    [RuntimeError("secret model text"), r'{"kind":"type","target":"e1","text":"secret \ud83d"}'],
)
async def test_an_unexpected_error_ends_the_task_safely(answer: str | Exception) -> None:
    class Model:
        async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
            if isinstance(answer, Exception):
                raise answer
            return answer

    sent: list[p.messages.Body] = []

    async def send(body: p.messages.Body) -> None:
        p.encode(body)
        sent.append(body)

    session = Session(Model(), send)
    await session.handle(p.TextInput(text="x"))
    await session.handle(EMPTY)
    assert session._job is not None
    await asyncio.wait_for(session._job, 1)
    last = sent[-1]
    assert isinstance(last, p.State) and last.state == "Done" and last.failed
    assert not session._pending
    said = [m.text for m in sent if isinstance(m, p.Say)]
    assert said[-1] == "Something went wrong on my side, so I stopped this task."


async def test_a_403_tries_the_next_model() -> None:
    asked: list[str] = []
    client = client_for({"a": [(403, "", "stop")], "b": [(200, GOOD, "stop")]}, asked)
    assert await client.complete([]) == GOOD
    assert asked == ["a", "b"]


@pytest.mark.parametrize("second", [403, 500])
async def test_the_key_message_shows_when_a_403_and_nothing_answers(second: int) -> None:
    asked: list[str] = []
    client = client_for({"a": [(403, "", "stop")], "b": [(second, "", "stop")]}, asked)
    with pytest.raises(ProviderError, match="API key"):
        await client.complete([])
    assert asked == ["a", "b"]


async def test_a_401_stops_at_once() -> None:
    asked: list[str] = []
    client = client_for({"a": [(401, "", "stop")], "b": [(200, GOOD, "stop")]}, asked)
    with pytest.raises(ProviderError, match="API key"):
        await client.complete([])
    assert asked == ["a"]
