"""Reading answers aloud with the Windows voice (SAPI SpVoice). Off unless chosen in Settings; no network.

Only the text of an answer and the title of a Confirm card are spoken. Nothing that looks like a key is, and
text this task typed or wrote is replaced, as the audit log keeps only its length (INV-9).
"""

from __future__ import annotations

import contextlib
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol

from updraft_host import preferences
from updraft_host.tools import redact

MAX_SPOKEN = 400
PRIVATE_ARGS = ("text", "content", "subject", "body")  # what the audit log replaces with a length
_ASYNC, _PURGE, _NOT_XML = 1, 2, 16  # SpeechVoiceSpeakFlags
# A password has no format to recognise, so an answer that talks about one is left on screen.
_ABOUT_A_SECRET = re.compile(
    r"\b(pass(word|code|phrase)s?|pin|otp|one[- ]time (code|password)|verification code)\b", re.IGNORECASE
)
_MARKDOWN = (
    (re.compile(r"(```|~~~).*?(\1|\Z)", re.DOTALL), " "),  # code is not worth hearing
    (re.compile(r"!?\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"https?://\S+"), "link"),
    (re.compile(r"^\s*(#{1,6}|>|[-*+]|\d+\.)\s+", re.MULTILINE), ""),
    (re.compile(r"[*`|]|~~|(?<!\w)_+|_+(?!\w)"), ""),
)


def _hide(text: str, values: Iterable[str]) -> str:
    for value in values:
        # Any run of spaces or line breaks: the answer may carry the same words on one line.
        found = r"\s+".join(map(re.escape, value.split()))
        if not found:
            continue
        # A short plain word is matched whole, or "cat" would eat "category".
        if len(value) < 8 and value.isascii() and value.isalpha():
            found = rf"(?<![A-Za-z]){found}(?![A-Za-z])"
        text = re.sub(found, "hidden text", text, flags=re.IGNORECASE)
    return text


def speakable(text: str, private: Iterable[str] = ()) -> str:
    """``text`` as it may be spoken, or "" if it must not be."""
    if redact(text) != text or _ABOUT_A_SECRET.search(text):
        return ""
    values = sorted(private, key=len, reverse=True)
    text = _hide(text, values)
    for pattern, replacement in _MARKDOWN:
        text = pattern.sub(replacement, text)
    text = " ".join(text.split())
    text = "".join(c for c in text if not unicodedata.category(c).startswith("C"))
    text = _hide(text, values)  # stripped markup or hidden characters can uncover a value
    # markup or hidden characters can split a key or a word so that only now it looks like one
    if redact(text) != text or _ABOUT_A_SECRET.search(text):
        return ""
    if len(text) > MAX_SPOKEN:
        cut = text[: MAX_SPOKEN + 1]
        text = cut.rsplit(" ", 1)[0] if " " in cut else cut[:MAX_SPOKEN]
    return text


class Speaker(Protocol):
    def say(self, text: str) -> None: ...
    def stop(self) -> None: ...


def _windows_voice() -> Any:
    import comtypes.client

    return comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)


class SapiSpeaker:
    """The built-in voice. Speaking returns at once; a missing voice or a COM error means silence."""

    def __init__(self, create: Callable[[], Any] = _windows_voice) -> None:
        self._create = create
        self._voice: Any = None

    def say(self, text: str) -> None:
        with contextlib.suppress(Exception):
            if self._voice is None:
                self._voice = self._create()
            self._voice.Speak(text, _ASYNC | _PURGE | _NOT_XML)

    def stop(self) -> None:
        if self._voice is not None:
            with contextlib.suppress(Exception):
                self._voice.Speak("", _ASYNC | _PURGE)


class Readout:
    """What the controller talks to: it knows the setting and what must not be read back."""

    def __init__(self, speaker: Speaker) -> None:
        self.speaker = speaker
        self.private: list[str] = []

    def keep_private(self, args: Mapping[str, Any]) -> None:
        values = (str(args.get(name) or "").strip() for name in PRIVATE_ARGS)
        self.private += [value for value in values if len(value) >= 3]

    def say(self, text: str) -> None:
        if preferences.load().read_aloud and (spoken := speakable(text, self.private)):
            self.speaker.say(spoken)

    def stop(self) -> None:
        self.speaker.stop()

    def new_task(self) -> None:
        self.private = []
