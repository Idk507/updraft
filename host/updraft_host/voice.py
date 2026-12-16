"""Push-to-talk: from a held hotkey (or the mic button) to a spoken task (ADR 0007).

The rule throughout: a voice can stop Updraft or give it a new task, and nothing more. It cannot resume a
paused task and it cannot answer a review card. This class has no path to either.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Callable
from typing import Protocol

import updraft_protocol as p
from PySide6.QtCore import QObject, QTimer

from updraft_host.audio import MAX_SECONDS, MicError, Recorder, problem_with
from updraft_host.audit import AuditLog

TAP_SECONDS = 0.35
ANSWER_TIMEOUT_MS = 25_000
STOP_WORDS = frozenset({"stop", "stop it", "stop that", "cancel", "cancel that", "never mind", "nevermind"})
RESUME_WORDS = frozenset({"continue", "resume", "carry on", "go on"})


def normalise(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


class Host(Protocol):
    """What voice needs from the controller."""

    @property
    def running(self) -> bool: ...
    @property
    def starting(self) -> bool: ...
    def review_pending(self) -> bool: ...
    def message(self, text: str) -> None: ...
    def show_listening(self, state: str) -> None: ...
    def show_for_typing(self) -> None: ...
    def interrupt(self, kind: str, text: str) -> None: ...
    def spoken_task(self, text: str) -> None: ...
    def send(self, body: p.messages.Body) -> None: ...


class Voice(QObject):
    def __init__(
        self,
        host: Host,
        recorder: Recorder,
        audit: AuditLog,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ) -> None:
        super().__init__()
        self._host, self._recorder, self._audit, self._new_id = host, recorder, audit, new_id
        self.recording = False
        self.waiting_for = ""  # id of the recording being transcribed, or ""
        self._too_long = QTimer(self)
        self._too_long.setSingleShot(True)
        self._too_long.timeout.connect(self.finish)
        self._no_answer = QTimer(self)
        self._no_answer.setSingleShot(True)
        self._no_answer.timeout.connect(self._gave_up)

    @property
    def active(self) -> bool:
        return self.recording or bool(self.waiting_for)

    def on_press(self) -> None:
        if not self.recording:
            self.start()

    def on_release(self, held: float) -> None:
        if held < TAP_SECONDS:  # a tap means "I want to type"
            self.cancel()
            self._host.show_for_typing()
        elif self.recording:
            self.finish()

    def start(self) -> None:
        if self._host.review_pending():
            self._host.message("Answer the question on screen first, with the mouse.")
            self._host.show_listening("off")
            return
        if self._host.running or self._host.starting:
            self._host.interrupt("hotkey", "Paused to listen.")
        self.cancel()
        try:
            self._recorder.start()
        except MicError as exc:
            self._host.message(str(exc))
            self._host.show_listening("off")
            return
        self.recording = True
        self._too_long.start(MAX_SECONDS * 1000)
        self._audit.write("voice.listening", "user")
        self.refresh()

    def refresh(self) -> None:
        """Put the voice state back on the bar (a pause message may have replaced it)."""
        if self.recording:
            self._host.show_listening("listening")
            self._host.message("Listening... let go when you are done.")
        elif self.waiting_for:
            self._host.show_listening("thinking")
            self._host.message("Got it, one second...")

    def finish(self) -> None:
        if not self.recording:
            return
        self.recording = False
        self._too_long.stop()
        try:
            pcm = self._recorder.stop()
        except MicError as exc:
            self._host.show_listening("off")
            self._host.message(str(exc))
            return
        problem = problem_with(pcm)
        if problem:
            self._host.show_listening("off")
            self._host.message(problem)
            return
        self.waiting_for = self._new_id()
        self._no_answer.start(ANSWER_TIMEOUT_MS)
        self._host.send(
            p.AudioUtterance(utterance_id=self.waiting_for, pcm16_b64=base64.b64encode(pcm).decode("ascii"))
        )
        self.refresh()

    def cancel(self) -> None:
        """Forget the recording and any answer that is still on its way."""
        if self.recording:
            self.recording = False
            self._recorder.stop()
        self.waiting_for = ""
        self._too_long.stop()
        self._no_answer.stop()
        self._host.show_listening("off")

    def _gave_up(self) -> None:
        self.cancel()
        self._host.message("I could not reach the speech service. You can type instead.")

    def on_transcript(self, answer: p.Transcript) -> None:
        if not self.waiting_for or answer.utterance_id != self.waiting_for:
            return  # cancelled, or from an older recording
        self.waiting_for = ""
        self._no_answer.stop()
        self._host.show_listening("off")
        if answer.error:
            self._audit.write("voice.failed", "agent")
            self._host.message(f"I could not understand that: {answer.error}")
            return
        words = normalise(answer.text)
        if not words:
            self._host.message("I did not catch that. Try again, or type it.")
        elif words in STOP_WORDS:
            self._audit.write("voice.stop", "user")
            self._host.interrupt("stop_button", "Stopped.")
        elif words in RESUME_WORDS:
            self._host.message("I don't resume by voice. Type continue to carry on.")
        elif self._host.running or self._host.starting or self._host.review_pending():
            self._host.message("I am busy with something else. Press Stop first.")
        else:
            self._host.spoken_task(answer.text.strip())
