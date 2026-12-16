"""The microphone, for push-to-talk (ADR 0007).

It is open only between ``start`` and ``stop``. What it hears is kept in memory, handed over once, and never
written to disk (INV-9).
"""

from __future__ import annotations

import contextlib
import threading
import wave
from pathlib import Path
from typing import Any, Protocol

import numpy as np

SAMPLE_RATE = 16000
MAX_SECONDS = 30
MIN_SECONDS = 0.4
QUIET_PEAK = 500  # of 32767. Below this the recording is room noise, and speech models invent words for it


class MicError(RuntimeError):
    """The microphone could not be used. The message is safe to show."""


class Recorder(Protocol):
    def start(self) -> None: ...
    def stop(self) -> bytes: ...


def problem_with(pcm: bytes) -> str:
    """Why this recording is not worth sending, or "" if it is."""
    samples = np.frombuffer(pcm, dtype=np.int16)
    if len(samples) < SAMPLE_RATE * MIN_SECONDS:
        return "That was too short. Hold the keys down while you speak."
    if int(np.abs(samples.astype(np.int32)).max()) < QUIET_PEAK:
        return "I could not hear anything. Check that your microphone is not muted."
    return ""


class Microphone:
    """The default Windows input device, 16 kHz mono 16-bit."""

    def __init__(self) -> None:
        self._stream: Any = None
        self._chunks: list[bytes] = []
        self._size = 0
        self._lock = threading.Lock()
        threading.Thread(target=self._warm_up, daemon=True).start()

    @staticmethod
    def _warm_up() -> None:
        # Loading PortAudio takes about a second, which would cut off the first words of the first recording.
        with contextlib.suppress(Exception):
            import sounddevice  # noqa: F401

    def start(self) -> None:
        import sounddevice as sd

        self.stop()
        limit = SAMPLE_RATE * MAX_SECONDS * 2

        def heard(data: Any, frames: int, when: Any, status: Any) -> None:
            chunk = bytes(data)
            with self._lock:
                if self._size < limit:
                    self._chunks.append(chunk)
                    self._size += len(chunk)

        try:
            self._stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16", callback=heard
            )
            self._stream.start()
        except Exception as exc:
            self.stop()
            raise MicError(
                "I cannot open the microphone. Check Windows Settings > Privacy > Microphone."
            ) from exc

    def stop(self) -> bytes:
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
            with contextlib.suppress(Exception):
                stream.close()
        with self._lock:
            pcm, self._chunks, self._size = b"".join(self._chunks), [], 0
        return pcm


class WavFile:
    """A recording from a file instead of the microphone, for end-to-end tests."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._on = False

    def start(self) -> None:
        self._on = True

    def stop(self) -> bytes:
        if not self._on:
            return b""
        self._on = False
        with wave.open(str(self._path)) as clip:
            if (clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) != (SAMPLE_RATE, 1, 2):
                raise MicError("the test recording must be 16 kHz mono 16-bit")
            return bytes(clip.readframes(clip.getnframes()))
