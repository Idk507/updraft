"""Reading answers aloud (Settings, off by default), with a fake speaker: the tests make no sound."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import updraft_protocol as p
from test_receipts import Host, no_windows, write  # noqa: F401 - no_windows is an autouse fixture
from updraft_host import preferences
from updraft_host.__main__ import Controller
from updraft_host.readout import MAX_SPOKEN, Readout, SapiSpeaker, speakable

pytestmark = pytest.mark.safety
KEY = "nvapi-not-real"


class FakeSpeaker:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.stops = 0

    def say(self, text: str) -> None:
        self.said.append(text)

    def stop(self) -> None:
        self.stops += 1


@pytest.fixture(autouse=True)
def settings_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(preferences.PATH_ENV, str(tmp_path / "settings.json"))


def turn_on() -> None:
    preferences.save(preferences.Preferences(read_aloud=True))


def speaking_host(tmp_path: Path) -> tuple[Host, FakeSpeaker]:
    host, speaker = Host(tmp_path), FakeSpeaker()
    host.readout = Readout(speaker)
    host.mouse_only = set()
    host.asking = False
    return host, speaker


def test_off_by_default_and_saved_with_the_other_preferences() -> None:
    assert preferences.load().read_aloud is False
    turn_on()
    assert preferences.load() == preferences.Preferences(mode="drive", read_aloud=True)


def test_nothing_is_said_while_the_option_is_off(tmp_path: Path) -> None:
    host, speaker = speaking_host(tmp_path)
    host.last_say = "Your note is ready."
    host.complete()
    assert speaker.said == []


def test_the_answer_is_said_without_the_step_list(tmp_path: Path) -> None:
    turn_on()
    host, speaker = speaking_host(tmp_path)
    host.on_command(write())
    host.last_say = "Your **note** is ready."
    host.complete()
    assert speaker.said == ["Your note is ready."]


def test_with_no_words_from_the_model_the_status_is_said(tmp_path: Path) -> None:
    turn_on()
    host, speaker = speaking_host(tmp_path)
    host.complete()
    assert speaker.said == ["Done."]


def test_a_failed_task_is_not_said_as_a_plain_success(tmp_path: Path) -> None:
    turn_on()
    host, speaker = speaking_host(tmp_path)
    host.last_say = "Here it is."
    host.complete(failed=True)
    assert speaker.said == ["I could not finish that. Here it is."]


def test_text_typed_in_the_task_is_not_read_back(tmp_path: Path) -> None:
    turn_on()
    host, speaker = speaking_host(tmp_path)
    host.on_command(write(content="swordfish plan"))
    host.last_say = "I wrote Swordfish plan into hello.txt."
    host.complete()
    assert speaker.said == ["I wrote hidden text into hello.txt."]


def test_a_confirm_card_says_its_headline_only_and_answering_stops_it(tmp_path: Path) -> None:
    turn_on()
    host, speaker = speaking_host(tmp_path)
    command = p.Command(cid="c1", kind="shell", args={"command": "Remove-Item a.txt"}, verdict="allow")
    host.on_command(command)
    assert speaker.said == ["Run this command?"]
    before = speaker.stops
    host.on_cancelled("c1", "user")
    assert speaker.stops > before


def test_stop_and_pause_stop_the_voice(tmp_path: Path) -> None:
    host, speaker = speaking_host(tmp_path)
    host.interrupt("stop_button", "Stopped.")
    host.interrupt("mouse", "Paused.")
    assert speaker.stops == 2 and speaker.said == []


def test_a_new_task_stops_the_voice_and_forgets_what_was_typed(tmp_path: Path) -> None:
    host, speaker = speaking_host(tmp_path)
    host.running, host.settings, host.args = False, None, SimpleNamespace(mode="drive")  # type: ignore[attr-defined]
    host.voice = SimpleNamespace(cancel=lambda: None)  # type: ignore[attr-defined]
    host.ensure_bar = lambda: True  # type: ignore[attr-defined]
    host.shell.is_blocked = False
    host.shell.release_bar_focus = lambda: None
    host.readout.keep_private({"text": "old words"})
    Controller.on_task(host, "next")  # type: ignore[arg-type]
    assert speaker.stops == 1 and host.readout.private == []


@pytest.mark.parametrize("how", ["talk key", "mic button"])
def test_push_to_talk_stops_the_voice_before_the_microphone_opens(how: str) -> None:
    order: list[str] = []
    host: Any = SimpleNamespace(
        readout=SimpleNamespace(stop=lambda: order.append("quiet")),
        settings=None,
        running=False,
        voice=SimpleNamespace(on_press=lambda: order.append("mic"), start=lambda: order.append("mic")),
    )
    if how == "talk key":
        Controller.on_talk_key(host)
    else:
        Controller.on_mic(host, True)
    assert order == ["quiet", "mic"]


def test_markdown_is_stripped() -> None:
    text = "## Result\n\n- **Two** files in `C:\\a_b`\n1. [the page](https://example.com/x)\n```\ncode\n```"
    assert speakable(text) == "Result Two files in C:\\a_b the page"


def test_long_text_is_cut_at_a_word() -> None:
    spoken = speakable("word " * 200)
    assert len(spoken) <= MAX_SPOKEN and spoken.endswith("word")


@pytest.mark.parametrize("text", [f"Your key is {KEY}.", f"Your key is **{KEY[:6]}**{KEY[6:]}."])
def test_inv9_text_the_log_would_redact_is_not_said(text: str) -> None:
    assert speakable(text) == ""


def test_the_windows_voice_is_asynchronous_and_purges() -> None:
    calls: list[tuple[str, int]] = []
    made: list[int] = []

    def create() -> Any:
        made.append(1)
        return SimpleNamespace(Speak=lambda text, flags: calls.append((text, flags)))

    speaker = SapiSpeaker(create)
    speaker.stop()
    assert made == []  # nothing is loaded until there is something to say
    speaker.say("<b>hi</b>")
    speaker.stop()
    assert calls == [("<b>hi</b>", 1 | 2 | 16), ("", 1 | 2)] and made == [1]


def test_no_voice_or_a_com_error_is_silent() -> None:
    def broken() -> Any:
        raise OSError("no voice")

    def speak(text: str, flags: int) -> None:
        raise OSError("COM")

    for speaker in (SapiSpeaker(broken), SapiSpeaker(lambda: SimpleNamespace(Speak=speak))):
        speaker.say("hi")
        speaker.stop()


@pytest.mark.parametrize(
    "text",
    [
        "The password is Sunflower-42.",
        "Your Wi-Fi passcode: blue horse",
        "Passwords are in notes.txt: hunter2",
        "The PIN is 4821",
        "Your OTP is 553201",
        "Here is the verification code 90311",
        "Passphrase = correct horse",
    ],
)
def test_inv9_an_answer_about_a_password_is_not_said(text: str) -> None:
    assert speakable(text) == ""


@pytest.mark.parametrize("text", ["I opened the spinning wheel.", "Your passport is in Documents."])
def test_ordinary_words_that_look_close_are_still_said(text: str) -> None:
    assert speakable(text) == text


def test_inv9_a_short_private_word_is_hidden_without_eating_longer_words() -> None:
    assert speakable("The category for the cat.", ["cat"]) == "The category for the hidden text."
    for said in ("It says _hunter2_ now.", "It says __hunter2__ now.", "It says hunter2abc now."):
        assert "hunter2" not in speakable(said, ["hunter2"])


@pytest.mark.parametrize("ending", ["done", "stopped", "paused"])
def test_inv7_a_question_while_paused_keeps_the_paused_task(tmp_path: Path, ending: str) -> None:
    host, _ = speaking_host(tmp_path)
    host.running, host.settings, host.args = False, None, SimpleNamespace(mode="drive")  # type: ignore[attr-defined]
    host.voice = SimpleNamespace(cancel=lambda: None)  # type: ignore[attr-defined]
    host.shell.is_blocked, host.ensure_bar, host.target = False, lambda: True, None  # type: ignore[attr-defined]
    host.shell.release_bar_focus = lambda: None  # type: ignore[attr-defined]
    host.task, host.tainted, host.paged, host.follow_up = "type my note", True, True, True
    host.readout.keep_private({"text": "swordfish"})
    receipts = host.receipts
    Controller.on_task(host, "what time is it")  # type: ignore[arg-type]
    if ending == "done":
        host.last_say, host.last_own = "It is noon.", True
        host.complete()
    else:
        host.interrupt("mouse" if ending == "paused" else "stop_button", "x")
    assert host.task == "type my note" and host.tainted and host.paged and host.receipts is receipts
    assert host.readout.private == ["swordfish"]


def test_inv9_private_text_is_hidden_when_the_answer_puts_it_on_one_line() -> None:
    private = "Dear Ann,\nI am seeing a doctor on Monday"
    said = speakable("I typed: Dear Ann, I am seeing a doctor on Monday", [private])
    assert "doctor" not in said
