"""A model that timed out is not waited for again on the next step."""

import asyncio

import httpx
from updraft.providers.nim import Lane, NimClient


def test_a_model_that_timed_out_is_tried_last() -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        model = "slow" if b'"slow"' in request.content else "quick"
        asked.append(model)
        if model == "slow":
            raise httpx.ReadTimeout("too slow", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    lane = Lane("http://x", "K", ("slow", "quick"), max_tokens=10, temperature=0.0, timeout_s=1.0)
    client = NimClient(lane, env={"K": "k"}, client=httpx.AsyncClient(transport=httpx.MockTransport(answer)))

    async def twice() -> None:
        await client.complete([])
        await client.complete([])

    asyncio.run(twice())
    assert asked == ["slow", "quick", "quick"]
