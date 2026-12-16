"""Speech to text on NVIDIA's hosted models (ADR 0007), with the same key as the planner.

The models are tried in the order `engine/config.toml` lists them. Audio is held in memory only, and an error
message never carries the provider's own text, which can contain account details (INV-9).
"""

from __future__ import annotations

import asyncio
import os
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class SpeechError(RuntimeError):
    """No speech model answered. The message is safe to show."""


@dataclass(frozen=True)
class SpeechModel:
    name: str
    function_id: str
    language: str


@dataclass(frozen=True)
class SpeechConfig:
    server: str
    api_key_env: str
    models: tuple[SpeechModel, ...]
    timeout_s: float


def load_speech(path: Path) -> SpeechConfig:
    section = tomllib.loads(path.read_text(encoding="utf-8"))["speech"]
    models = tuple(
        SpeechModel(str(m["name"]), str(m["function_id"]), str(m["language"])) for m in section["models"]
    )
    if not models:
        raise SpeechError("no speech model is configured")
    return SpeechConfig(
        server=str(section.get("server", "grpc.nvcf.nvidia.com:443")),
        api_key_env=str(section.get("api_key_env", "NVIDIA_API_KEY")),
        models=models,
        timeout_s=float(section.get("timeout_s", 10)),
    )


Recognise = Callable[[SpeechModel, bytes, int], str]


def riva_recogniser(server: str, key: str, timeout_s: float) -> Recognise:
    """A blocking call to one NVIDIA-hosted Riva model over gRPC."""

    services: dict[str, Any] = {}  # one connection per model, reused: a new one costs most of a second

    def recognise(model: SpeechModel, pcm: bytes, sample_rate: int) -> str:
        import riva.client  # heavy (grpc), so only loaded when voice is first used

        service = services.get(model.function_id)
        if service is None:
            auth = riva.client.Auth(
                use_ssl=True,
                uri=server,
                metadata_args=[["function-id", model.function_id], ["authorization", f"Bearer {key}"]],
            )
            service = services[model.function_id] = riva.client.ASRService(auth)
        config = riva.client.RecognitionConfig(
            encoding=riva.client.AudioEncoding.LINEAR_PCM,
            sample_rate_hertz=sample_rate,
            audio_channel_count=1,
            language_code=model.language,
            max_alternatives=1,
            enable_automatic_punctuation=True,
        )
        call = service.offline_recognize(pcm, config, future=True)
        reply = call.result(timeout=timeout_s)
        parts = [r.alternatives[0].transcript.strip() for r in reply.results if r.alternatives]
        return " ".join(part for part in parts if part)

    return recognise


class Transcriber:
    def __init__(self, models: Sequence[SpeechModel], recognise: Recognise, timeout_s: float) -> None:
        self._models = tuple(models)
        self._recognise = recognise
        self._timeout_s = timeout_s

    @classmethod
    def from_config(cls, path: Path, env: Mapping[str, str] | None = None) -> Transcriber:
        config = load_speech(path)
        key = (env if env is not None else os.environ).get(config.api_key_env, "")
        if not key:
            raise SpeechError(f"the environment variable {config.api_key_env} is not set")
        return cls(config.models, riva_recogniser(config.server, key, config.timeout_s), config.timeout_s)

    async def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        failures = []
        for model in self._models:
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(self._recognise, model, pcm, sample_rate), self._timeout_s + 2
                )
            except Exception as exc:  # any provider failure: try the next model
                failures.append(f"{model.name}: {type(exc).__name__}")
        raise SpeechError("no speech model answered (" + "; ".join(failures) + ")")
