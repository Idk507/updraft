"""A slow model no longer holds up the step: the next one is asked too and the first answer wins."""

import asyncio

import httpx
import pytest
from updraft.providers.nim import BAD_KEY, Lane, NimClient, ProviderError


def client(handler, hedge: float = 0.05) -> NimClient:  # type: ignore[no-untyped-def]
    lane = Lane("http://x", "K", ("slow", "quick", "third"), 10, 0.0, 5.0, hedge)
    return NimClient(lane, {"K": "k"}, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def reply(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def test_the_quick_one_wins_and_the_slow_one_goes_last_next_time() -> None:
    asked: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        model = "slow" if b'"slow"' in request.content else "quick"
        asked.append(model)
        if model == "slow":
            await asyncio.sleep(3)
        return reply(model)

    nim = client(handler)
    assert await nim.complete([]) == "quick"
    assert asked == ["slow", "quick"]  # never a third at the same time
    assert nim._order()[-1] == "slow"


async def test_a_refused_key_is_still_reported() -> None:
    nim = client(lambda request: httpx.Response(401))
    with pytest.raises(ProviderError, match="API key"):
        await nim.complete([])
    assert BAD_KEY


async def test_every_failure_is_listed() -> None:
    nim = client(lambda request: httpx.Response(500))
    with pytest.raises(ProviderError, match="slow: HTTP 500; quick: HTTP 500; third: HTTP 500"):
        await nim.complete([])
