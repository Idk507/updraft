"""Speech to text and how a spoken task is treated. No network: the recogniser is a fake."""

import asyncio
import base64
from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft.server import Session
from updraft.speech import SpeechError, SpeechModel, Transcriber, load_speech

MODELS = (SpeechModel("first", "a", "multi"), SpeechModel("second", "b", "en-US"))


def test_the_shipped_config_loads() -> None:
    config = load_speech(Path(__file__).resolve().parents[1] / "config.toml")
    assert config.models[0].name == "whisper-large-v3"


async def test_the_next_model_is_used_when_the_first_fails() -> None:
    def recognise(model: SpeechModel, pcm: bytes, rate: int) -> str:
        if model.name == "first":
            raise ConnectionError
        return "open VS Code"

    assert await Transcriber(MODELS, recognise, 1).transcribe(b"\0\0", 16000) == "open VS Code"


async def test_inv9_the_providers_own_error_text_is_never_passed_on() -> None:
    def recognise(model: SpeechModel, pcm: bytes, rate: int) -> str:
        raise RuntimeError("Not found for account 'placeholder-account' Bearer placeholder-key")

    with pytest.raises(SpeechError) as caught:
        await Transcriber(MODELS, recognise, 1).transcribe(b"\0\0", 16000)
    assert "placeholder" not in str(caught.value)


def session_with(speech: Any, answers: list[str]) -> tuple[Session, list[p.messages.Body]]:
    sent: list[p.messages.Body] = []

    class Model:
        async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
            return answers.pop(0)

    async def send(body: p.messages.Body) -> None:
        sent.append(body)

    return Session(Model(), send, speech), sent


async def test_a_recording_comes_back_as_one_transcript() -> None:
    speech = Transcriber(MODELS, lambda model, pcm, rate: " open VS Code ", 1)
    session, sent = session_with(speech, [])
    await session.handle(p.AudioUtterance(utterance_id="u1", pcm16_b64=base64.b64encode(b"\0\0").decode()))
    await asyncio.gather(*session._listening)
    assert sent == [p.Transcript(utterance_id="u1", text="open VS Code")]


async def test_without_a_speech_model_the_answer_is_an_error_not_silence() -> None:
    session, sent = session_with(None, [])
    await session.handle(p.AudioUtterance(utterance_id="u1", pcm16_b64="AAA="))
    await asyncio.gather(*session._listening)
    assert sent == [p.Transcript(utterance_id="u1", error="voice is not set up")]


@pytest.mark.parametrize(("source", "verdict"), [("typed", "allow"), ("voice", "confirm")])
async def test_inv7_a_web_address_in_a_spoken_task_needs_review(source: Any, verdict: str) -> None:
    session, sent = session_with(None, ['{"say":"Opening","kind":"browse","url":"https://example.com"}'])
    await session.handle(p.TextInput(text="open https://example.com", source=source))
    await session.handle(p.UiaSnapshot(window=p.WindowInfo(hwnd=0, title="", process=""), elements=[]))
    assert session._job is not None
    await session._job
    assert [c.verdict for m in sent if isinstance(m, p.Actions) for c in m.commands] == [verdict]


async def test_inv2_saying_continue_does_not_resume_the_previous_task() -> None:
    session, _ = session_with(None, [])
    await session.handle(p.TextInput(text="delete the old logs"))
    await session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    await session.handle(p.TextInput(text="Continue.", source="voice"))
    assert session.task == "Continue."


async def test_typing_continue_still_resumes() -> None:
    session, _ = session_with(None, [])
    await session.handle(p.TextInput(text="make a folder"))
    await session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    await session.handle(p.TextInput(text="continue"))
    assert session.task == "make a folder"
