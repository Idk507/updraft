"""OpenAI-compatible chat client for NVIDIA NIM. The key comes from the environment (INV-9)."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


class ProviderError(RuntimeError):
    """No configured model answered. The message is safe to show: it never contains the key or the prompt."""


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

    async def complete(self, messages: list[dict[str, Any]]) -> str:
        """Text of the first answer from the first model in the lane that responds."""
        failures: list[str] = []
        for model in self._lane.models:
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
                failures.append(f"{model}: {type(exc).__name__}")
                continue
            if response.status_code in (401, 403):  # every model uses the same key: no point trying the next
                raise ProviderError(
                    "NVIDIA did not accept your API key. "
                    "Open Settings from the Updraft icon in the tray to fix it."
                )
            if response.status_code != 200:
                failures.append(f"{model}: HTTP {response.status_code}")
                continue
            try:
                content = response.json()["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError):
                failures.append(f"{model}: unreadable response")
                continue
            if content:
                return str(content)
            failures.append(f"{model}: empty answer")
        raise ProviderError("no model answered (" + "; ".join(failures) + ")")

    async def aclose(self) -> None:
        await self._client.aclose()
