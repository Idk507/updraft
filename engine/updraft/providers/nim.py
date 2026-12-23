"""OpenAI-compatible chat client for NVIDIA NIM. The key comes from the environment (INV-9)."""

from __future__ import annotations

import os
import time
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

SLOW_FOR_S = 300.0  # how long a model that timed out or had a server error is tried last
BUSY_FOR_S = 60.0  # the same for a rate limit (429), which clears sooner


class ProviderError(RuntimeError):
    """No configured model answered. The message is safe to show: it never contains the key or the prompt."""


BAD_KEY = "NVIDIA did not accept your API key. Open Settings from the Updraft icon in the tray to fix it."


class Answer(str):
    """A model's text, remembering which model wrote it."""

    model: str

    def __new__(cls, text: str, model: str) -> Answer:
        answer = super().__new__(cls, text)
        answer.model = model
        return answer


@dataclass(frozen=True)
class Lane:
    base_url: str
    api_key_env: str
    models: tuple[str, ...]
    max_tokens: int
    temperature: float
    timeout_s: float


def load_lane(path: Path, name: str = "planner") -> Lane:
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    lane = config["lanes"][name]
    provider = config["providers"][lane["provider"]]
    return Lane(
        base_url=str(provider["base_url"]).rstrip("/"),
        api_key_env=str(provider.get("api_key_env", "NVIDIA_API_KEY")),
        models=(str(lane["model"]), *map(str, lane.get("fallbacks", []))),
        max_tokens=int(lane.get("max_tokens", 512)),
        temperature=float(lane.get("temperature", 0.2)),
        timeout_s=float(lane.get("timeout_s", 20)),
    )


class NimClient:
    def __init__(
        self, lane: Lane, env: Mapping[str, str] | None = None, client: httpx.AsyncClient | None = None
    ) -> None:
        self._lane = lane
        key = (env if env is not None else os.environ).get(lane.api_key_env, "")
        if not key:
            raise ProviderError(f"the environment variable {lane.api_key_env} is not set")
        self._headers = {"Authorization": f"Bearer {key}"}
        self._client = client or httpx.AsyncClient()
        self._slow_until: dict[str, float] = {}  # failing models, and until when they go last

    def _order(self) -> list[str]:
        """The lane's models, those that recently failed last: waiting for them again on every step made
        a whole task take minutes."""
        now = time.monotonic()
        return sorted(self._lane.models, key=lambda model: self._slow_until.get(model, 0.0) > now)

    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        """Text of the first answer from the first model in the lane that responds.

        ``skip`` names a model not to ask, unless it is the only one."""
        failures: list[str] = []
        forbidden = False
        order = self._order()
        for model in [m for m in order if m != skip] or order:
            try:
                response = await self._client.post(
                    f"{self._lane.base_url}/chat/completions",
                    headers=self._headers,
                    json={
                        "model": model,
                        "messages": messages,
                        "max_tokens": self._lane.max_tokens,
                        "temperature": self._lane.temperature,
                    },
                    timeout=self._lane.timeout_s,
                )
            except httpx.HTTPError as exc:
                if isinstance(exc, httpx.TimeoutException):
                    self._cool(model, SLOW_FOR_S)
                failures.append(f"{model}: {type(exc).__name__}")
                continue
            if response.status_code == 401:  # every model uses the same key: no point trying the next
                raise ProviderError(BAD_KEY)
            if response.status_code != 200:
                forbidden = forbidden or response.status_code == 403  # may be this model only
                if response.status_code == 429:
                    self._cool(model, BUSY_FOR_S)
                elif response.status_code >= 500:
                    self._cool(model, SLOW_FOR_S)
                failures.append(f"{model}: HTTP {response.status_code}")
                continue
            try:
                choice = response.json()["choices"][0]
                content = choice["message"]["content"]
                cut_off = choice.get("finish_reason") == "length"
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                failures.append(f"{model}: unreadable response")
                continue
            if cut_off:
                failures.append(f"{model}: answer cut off")
                continue
            if content:
                return Answer(str(content), model)
            failures.append(f"{model}: empty answer")
        if forbidden:
            raise ProviderError(BAD_KEY)
        raise ProviderError("no model answered (" + "; ".join(failures) + ")")

    def _cool(self, model: str, seconds: float) -> None:
        self._slow_until[model] = time.monotonic() + seconds

    async def aclose(self) -> None:
        await self._client.aclose()
