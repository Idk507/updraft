"""Instant commands (ADR 0012, R5): a few exact phrases skip the model, never the gate."""

import time
from typing import Any

import pytest
import updraft_protocol as p
from updraft import instant
from updraft.server import Session


class NoModel:
    """Fails the test if anything asks the model."""

    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        raise AssertionError("the model was called")


class Model:
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        self.calls += 1
        return '{"say":"the model answered","kind":"done"}'


def document(eid: str, size: int, *, enabled: bool = True) -> p.Element:
    return p.Element(eid=eid, type="Document", name="Page", bounds=(0, 0, size, size), enabled=enabled)


def snapshot(*elements: p.Element, look: str = "look-1") -> p.UiaSnapshot:
    window = p.WindowInfo(hwnd=1, title="Updraft Fixture", process="python.exe")
    return p.UiaSnapshot(id=look, window=window, elements=list(elements))


async def start(
    model: NoModel | Model, text: str, source: str = "typed"
) -> tuple[Session, list[p.messages.Body]]:
    sent: list[p.messages.Body] = []

    async def send(body: p.messages.Body) -> None:
        sent.append(body)

    session = Session(model, send)
    await session.handle(p.TextInput(text=text, source=source))  # type: ignore[arg-type]
    return session, sent


async def look(session: Session, snap: p.UiaSnapshot) -> None:
    await session.handle(snap)
    if session._job is not None:
        await session._job


def commands(sent: list[p.messages.Body]) -> list[p.Command]:
    return [c for m in sent if isinstance(m, p.Actions) for c in m.commands]


def said(sent: list[p.messages.Body]) -> list[str]:
    return [m.text for m in sent if isinstance(m, p.Say)]


@pytest.mark.parametrize(
    ("text", "source", "app"),
    [
        ("open notepad", "typed", "notepad"),
        ("Launch Calculator.", "typed", "calculator"),
        ("  Open VSCode!  ", "typed", "vscode"),
        ("Open Notepad.", "voice", "notepad"),
    ],
)
async def test_open_a_known_app_without_the_model(text: str, source: str, app: str) -> None:
    session, sent = await start(NoModel(), text, source)
    await look(session, snapshot())
    [command] = commands(sent)
    assert (command.kind, command.args, command.verdict) == ("open_app", {"app": app, "path": ""}, "allow")
    assert command.observation == "look-1" and command.reversibility == "R1"


@pytest.mark.parametrize(("text", "amount"), [("scroll down", -3), ("Scroll up.", 3)])
async def test_scroll_acts_on_the_largest_document(text: str, amount: int) -> None:
    session, sent = await start(NoModel(), text)
    pane = p.Element(eid="e9", type="Pane", name="", bounds=(0, 0, 900, 900))
    await look(session, snapshot(document("e1", 100), document("e2", 500), pane))
    [command] = commands(sent)
    assert (command.kind, command.target, command.args) == ("scroll", "e2", {"amount": amount})
    assert command.verdict == "allow" and command.observation == "look-1"


async def test_scroll_without_a_document_asks_the_model() -> None:
    model = Model()
    session, sent = await start(model, "scroll down")
    await look(session, snapshot(p.Element(eid="e1", type="List", name="Files", bounds=(0, 0, 9, 9))))
    assert model.calls == 1 and not commands(sent)


@pytest.mark.parametrize(
    "text",
    [
        "open the report and send it",
        "open notepad and type hello",
        "open notepad?",
        "please open notepad",
        "open word",
        "open notepad.exe",
        "open cmd",
        "open",
        "opennotepad",
        "scroll down a bit",
        "scroll",
        "don't scroll down",
        "continue",
    ],
)
@pytest.mark.parametrize("source", ["typed", "voice"])
async def test_anything_that_is_not_an_exact_phrase_goes_to_the_model(text: str, source: str) -> None:
    model = Model()
    session, sent = await start(model, text, source)
    await look(session, snapshot(document("e1", 100)))
    assert model.calls == 1 and said(sent) == ["the model answered"]


async def test_continue_after_an_instant_task_goes_to_the_model() -> None:
    model = Model()
    session, sent = await start(model, "open notepad")
    await look(session, snapshot())
    await session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    await session.handle(p.TextInput(text="continue"))
    await look(session, snapshot(look="look-2"))
    assert model.calls == 1 and len(commands(sent)) == 1


async def test_inv4_the_gate_still_reviews_an_instant_command_after_outside_text() -> None:
    session, sent = await start(NoModel(), "open notepad")
    session.tainted = True
    await look(session, snapshot())
    assert [c.verdict for c in commands(sent)] == ["confirm"]
    assert [m.ref for m in sent if isinstance(m, p.ConfirmRequest)] == ["c1"]


async def test_inv4_a_denied_instant_command_is_not_run_and_the_model_takes_over() -> None:
    model = Model()
    session, sent = await start(model, "scroll down")
    await look(session, snapshot(document("e1", 100, enabled=False)))
    assert [c.verdict for c in commands(sent)] == ["deny"]  # for the audit log only (INV-10)
    assert model.calls == 1 and "refused by the safety rules" in session.history[0]


async def test_after_an_ok_result_it_says_done_without_the_model() -> None:
    session, sent = await start(NoModel(), "open notepad")
    await look(session, snapshot())
    await session.handle(p.ActionResult(ref="c1", status="ok", output="opened notepad"))
    await look(session, snapshot(look="look-2"))
    assert said(sent)[-1] == "Done: opened notepad."
    assert sent[-1] == p.State(state="Done", task="open notepad")
    assert len(commands(sent)) == 1


@pytest.mark.parametrize("status", ["precondition_failed", "blocked", "error"])
async def test_any_other_result_falls_back_to_the_model(status: str) -> None:
    model = Model()
    session, sent = await start(model, "open notepad")
    await look(session, snapshot())
    await session.handle(p.ActionResult(ref="c1", status=status, error="no"))  # type: ignore[arg-type]
    await look(session, snapshot(look="look-2"))
    assert model.calls == 1 and said(sent)[-1] == "the model answered"
    assert f"-> {status} (no)" in session.history[0]


async def test_a_new_task_forgets_the_finished_instant_one() -> None:
    model = Model()
    session, sent = await start(model, "open notepad")
    await look(session, snapshot())
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(p.TextInput(text="what is on my screen"))
    await look(session, snapshot(look="look-2"))
    assert model.calls == 1 and said(sent)[-1] == "the model answered"


async def test_the_instant_decision_takes_no_model_call_and_little_time() -> None:
    session, sent = await start(NoModel(), "scroll down")
    big = snapshot(*(document(f"e{i}", i) for i in range(1, 501)))
    began = time.perf_counter()
    await look(session, big)
    assert time.perf_counter() - began < 2.0  # generous: a loaded machine; NoModel proves no call
    assert [c.target for c in commands(sent)] == ["e500"]


def test_every_app_the_planner_lists_is_instant() -> None:
    for app in ("vscode", "chrome", "notepad", "calculator", "paint", "explorer"):
        assert instant.match(f"open {app}") is not None


class Clicks(Model):
    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        self.calls += 1
        return '{"say":"clicking","kind":"click","target":"e2"}'


async def test_inv4_a_denied_instant_command_does_not_lend_its_done_to_the_models_step() -> None:
    model = Clicks()
    button = p.Element(eid="e2", type="Button", name="Next page", bounds=(0, 0, 10, 10), enabled=True)
    session, sent = await start(model, "scroll down")
    await look(session, snapshot(document("e1", 100, enabled=False), button))
    clicked = commands(sent)[-1]
    await session.handle(p.ActionResult(ref=clicked.cid, status="ok"))
    await look(session, snapshot(button, look="look-2"))
    assert model.calls == 2 and "Done: scrolled down." not in said(sent)


async def test_inv7_a_spoken_instant_command_is_reviewed_as_not_typed() -> None:
    session, sent = await start(NoModel(), "open notepad", source="voice")
    await look(session, snapshot())
    assert [c.origin_tags for c in commands(sent)] == [["USER_VOICE"]]


async def test_inv2_an_ok_after_stop_does_not_finish() -> None:
    session, sent = await start(NoModel(), "open notepad")
    await look(session, snapshot())
    await session.handle(p.UserInterrupt(kind="stop_button", state="paused"))
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await look(session, snapshot(look="look-2"))
    assert "Done: opened notepad." not in said(sent)


async def test_an_app_whose_window_did_not_show_up_is_not_called_opened() -> None:
    session, sent = await start(NoModel(), "open notepad")
    await look(session, snapshot())
    await session.handle(p.ActionResult(ref="c1", status="ok", output="opened notepad"))
    nothing = p.UiaSnapshot(id="look-2", window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])
    await look(session, nothing)
    assert "did not see its window show up" in said(sent)[-1] and "Done: opened notepad." not in said(sent)
    assert sent[-1] == p.State(state="Done", task="open notepad")


async def test_a_scroll_is_done_even_if_the_window_has_gone_since() -> None:
    session, sent = await start(NoModel(), "scroll down")
    await look(session, snapshot(document("e1", 100)))
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    nothing = p.UiaSnapshot(id="look-2", window=p.WindowInfo(hwnd=0, title="", process=""), elements=[])
    await look(session, nothing)
    assert said(sent)[-1] == "Done: scrolled down."


@pytest.mark.parametrize(
    ("text", "kind", "args"),
    [
        ("open youtube", "open_app", {"app": "chrome", "path": "https://youtube.com"}),
        ("open Gmail", "open_app", {"app": "chrome", "path": "https://mail.google.com"}),
        ("open calc", "open_app", {"app": "calculator", "path": ""}),
        ("volume up", "press", {"keys": "volumeup"}),
        ("mute", "press", {"keys": "volumemute"}),
    ],
)
async def test_more_phrases_skip_the_model_and_the_card(text: str, kind: str, args: dict[str, str]) -> None:
    session, sent = await start(NoModel(), text)
    await look(session, snapshot())
    [command] = commands(sent)
    assert (command.kind, command.args, command.verdict) == (kind, args, "allow")


async def test_a_new_tab_needs_a_browser() -> None:
    model = Model()
    session, _ = await start(model, "new tab")
    await look(session, snapshot())
    assert model.calls == 1


async def test_the_time_needs_no_look_and_no_model() -> None:
    _, sent = await start(NoModel(), "what time is it?")
    assert said(sent)[0].startswith("It is ")


@pytest.mark.parametrize("phrase", ["mute", "unmute"])
def test_mute_and_unmute_say_toggled_not_a_state_nobody_checked(phrase: str) -> None:
    quick = instant.match(phrase)
    assert quick is not None and quick.done == "Toggled mute."
