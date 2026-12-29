"""Push-to-talk, with a fake recorder and a fake host: no microphone, no network, no window."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import updraft_protocol as p
from updraft_host.audio import MicError, problem_with
from updraft_host.audit import AuditLog
from updraft_host.voice import Voice

SPEECH = (np.sin(np.arange(16000) / 5) * 8000).astype(np.int16).tobytes()
SILENCE = np.zeros(16000, dtype=np.int16).tobytes()


class FakeRecorder:
    def __init__(self, pcm: bytes = SPEECH, broken: bool = False) -> None:
        self.pcm, self.broken, self.open = pcm, broken, False

    def start(self) -> None:
        if self.broken:
            raise MicError("I cannot open the microphone.")
        self.open = True

    def stop(self) -> bytes:
        was, self.open = self.open, False
        return self.pcm if was else b""


class FakeHost:
    def __init__(self) -> None:
        self.running = False
        self.starting = False
        self.review = False
        self.messages: list[str] = []
        self.tasks: list[str] = []
        self.sent: list[Any] = []
        self.interrupts: list[str] = []
        self.typing = 0

    def review_pending(self) -> bool:
        return self.review

    def message(self, text: str) -> None:
        self.messages.append(text)

    def show_listening(self, state: str) -> None:
        pass

    def show_for_typing(self) -> None:
        self.typing += 1

    def interrupt(self, kind: str, text: str) -> None:
        self.running = self.starting = False
        self.interrupts.append(text)

    def spoken_task(self, text: str) -> None:
        self.tasks.append(text)

    def send(self, body: Any) -> None:
        self.sent.append(body)


@pytest.fixture
def parts(tmp_path: Path) -> tuple[Voice, FakeHost, FakeRecorder]:
    host, recorder = FakeHost(), FakeRecorder()
    return Voice(host, recorder, AuditLog(tmp_path), new_id=lambda: "u1"), host, recorder


def say(voice: Voice, text: str) -> None:
    voice.on_press()
    voice.on_release(1.5)
    voice.on_transcript(p.Transcript(utterance_id="u1", text=text))


def test_hold_speak_release_starts_a_task(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, _ = parts
    say(voice, "Open the demo folder in VS Code.")
    assert host.tasks == ["Open the demo folder in VS Code."]


def test_the_microphone_is_open_only_while_the_keys_are_held(
    parts: tuple[Voice, FakeHost, FakeRecorder],
) -> None:
    voice, _, recorder = parts
    assert not recorder.open
    voice.on_press()
    assert recorder.open
    voice.on_release(1.5)
    assert not recorder.open


def test_a_tap_opens_the_bar_for_typing_and_sends_nothing(
    parts: tuple[Voice, FakeHost, FakeRecorder],
) -> None:
    voice, host, recorder = parts
    voice.on_press()
    voice.on_release(0.1)
    assert host.typing == 1 and host.sent == [] and not recorder.open


def test_silence_is_not_sent_anywhere(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, recorder = parts
    recorder.pcm = SILENCE
    voice.on_press()
    voice.on_release(1.5)
    assert host.sent == [] and "could not hear" in host.messages[-1]


def test_a_very_short_recording_is_not_sent() -> None:
    assert "too short" in problem_with(SPEECH[:3000])


def test_a_broken_microphone_says_so(tmp_path: Path) -> None:
    host = FakeHost()
    voice = Voice(host, FakeRecorder(broken=True), AuditLog(tmp_path))
    voice.on_press()
    assert not voice.recording and "microphone" in host.messages[-1]


@pytest.mark.parametrize("text", ["Stop.", "stop it", "Cancel", "Never mind."])
def test_inv3_saying_stop_stops(parts: tuple[Voice, FakeHost, FakeRecorder], text: str) -> None:
    voice, host, _ = parts
    say(voice, text)
    assert host.interrupts == ["Stopped."] and host.tasks == []


@pytest.mark.parametrize("text", ["continue", "Resume.", "Carry on!", "go on"])
def test_inv2_voice_cannot_resume(parts: tuple[Voice, FakeHost, FakeRecorder], text: str) -> None:
    voice, host, _ = parts
    say(voice, text)
    assert host.tasks == [] and "Type continue" in host.messages[-1]


@pytest.mark.parametrize("text", ["yes", "confirm", "Yes, confirm."])
def test_inv5_voice_cannot_answer_a_review(parts: tuple[Voice, FakeHost, FakeRecorder], text: str) -> None:
    voice, host, recorder = parts
    host.review = True
    say(voice, text)
    assert not recorder.open and host.sent == [] and host.tasks == []


def test_inv5_words_that_arrive_after_a_review_appeared_start_nothing(
    parts: tuple[Voice, FakeHost, FakeRecorder],
) -> None:
    voice, host, _ = parts
    voice.on_press()
    voice.on_release(1.5)
    host.review = True
    voice.on_transcript(p.Transcript(utterance_id="u1", text="yes go ahead"))
    assert host.tasks == []


def test_inv1_holding_the_keys_pauses_a_running_task(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, _ = parts
    host.running = True
    voice.on_press()
    assert host.interrupts == ["Paused to listen."]


def test_inv3_talk_key_during_settle_cancels_the_start(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, _ = parts
    host.starting = True
    voice.on_press()
    assert host.interrupts == ["Paused to listen."] and not host.starting


def test_inv3_words_that_arrive_after_a_stop_start_nothing(
    parts: tuple[Voice, FakeHost, FakeRecorder],
) -> None:
    voice, host, _ = parts
    voice.on_press()
    voice.on_release(1.5)
    voice.cancel()
    voice.on_transcript(p.Transcript(utterance_id="u1", text="create a folder"))
    assert host.tasks == []


def test_an_answer_for_another_recording_is_ignored(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, _ = parts
    voice.on_press()
    voice.on_release(1.5)
    voice.on_transcript(p.Transcript(utterance_id="old", text="create a folder"))
    assert host.tasks == [] and voice.waiting_for == "u1"


def test_a_speech_error_is_shown(parts: tuple[Voice, FakeHost, FakeRecorder]) -> None:
    voice, host, _ = parts
    voice.on_press()
    voice.on_release(1.5)
    voice.on_transcript(p.Transcript(utterance_id="u1", error="no speech model answered"))
    assert "no speech model answered" in host.messages[-1]


def test_inv10_the_audit_log_never_contains_what_was_said(tmp_path: Path) -> None:
    host, audit = FakeHost(), AuditLog(tmp_path)
    voice = Voice(host, FakeRecorder(), audit, new_id=lambda: "u1")
    say(voice, "my secret plan for the weekend")
    assert "secret" not in audit.path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("spoken", "verdict"), [(False, "allow"), (True, "confirm")])
def test_inv7_the_host_does_not_count_a_transcript_as_typed(spoken: bool, verdict: str) -> None:
    from types import SimpleNamespace

    from updraft_host.__main__ import NO_APP, Controller

    state = SimpleNamespace(
        spoken=spoken,
        task="open https://example.com",
        snapshot=NO_APP,
        tainted=False,
        paged=False,
        saw_page=False,
        tools=lambda: SimpleNamespace(needs_review=lambda command: ""),
    )
    command = p.Command(
        action_id="a1", cid="c1", kind="browse", args={"url": "https://example.com"}, verdict="allow"
    )
    checked, _ = Controller.check(state, command)  # type: ignore[arg-type]
    assert checked.verdict == verdict
