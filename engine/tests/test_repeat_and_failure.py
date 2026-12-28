"""Live-test findings: typing repeated until timeout, and giving up reported as Done."""

import updraft_protocol as p
from test_engine_session import Scripted, drive, settle, snapshot
from updraft.server import Session

TYPE = '{"say":"Typing Alice","kind":"type","target":"e3","text":"Alice"}'
DONE = '{"kind":"done","say":"ok"}'


def typed(sent: list[p.messages.Body]) -> list[str]:
    return [c.cid for m in sent if isinstance(m, p.Actions) for c in m.commands if c.kind == "type"]


async def test_the_same_text_is_not_typed_into_the_same_box_twice_in_a_row() -> None:
    session, sent = await drive(Scripted(TYPE, TYPE, TYPE, TYPE))
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(snapshot())
    await settle(session)
    assert typed(sent) == ["c1"]
    last = sent[-1]
    assert isinstance(last, p.State) and last.state == "Done" and last.failed  # the rest may be undone
    assert [m.text for m in sent if isinstance(m, p.Say)][-1].startswith("That text is already typed")


async def test_text_that_did_not_get_typed_may_be_typed_again() -> None:
    session, sent = await drive(Scripted(TYPE, TYPE))
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="precondition_failed", error="focus moved"))
    await session.handle(snapshot())
    await settle(session)
    assert typed(sent) == ["c1", "c2"]


async def test_a_task_the_model_says_it_could_not_do_is_marked_failed() -> None:
    session, sent = await drive(Scripted('{"kind":"done","failed":true,"say":"I cannot click that."}'))
    await settle(session)
    last = sent[-1]
    assert isinstance(last, p.State) and last.failed


async def test_a_plain_done_is_not_marked_failed() -> None:
    session, sent = await drive(Scripted(DONE))
    await settle(session)
    last = sent[-1]
    assert isinstance(last, p.State) and not last.failed


def menu(*items: str) -> p.UiaSnapshot:
    base = snapshot()
    button = base.elements[0]  # e1, a button
    opened = [
        button.model_copy(update={"eid": f"e{n}", "type": "MenuItem", "name": x})
        for n, x in enumerate(items, 2)
    ]
    return base.model_copy(update={"elements": [button, *opened]})


async def test_the_button_that_opened_a_menu_is_not_clicked_again_to_close_it() -> None:
    new = '{"say":"Clicking New","kind":"click","target":"e1"}'
    folder = '{"say":"Choosing Folder","kind":"click","target":"e2"}'
    session, sent = await drive(Scripted(new, new, folder))
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(menu("Folder"))
    await settle(session)
    targets = [c.target for m in sent if isinstance(m, p.Actions) for c in m.commands]
    assert targets == ["e1", "e2"]


async def test_the_same_button_can_be_clicked_again_when_it_opened_nothing() -> None:
    one = '{"say":"Pressing One","kind":"click","target":"e1"}'
    session, sent = await drive(Scripted(one, one))
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(menu())
    await settle(session)
    assert len([m for m in sent if isinstance(m, p.Actions)]) == 2


SAVE = '{"say":"Clicking Save","kind":"click","target":"e1"}'


def clicks(sent: list[p.messages.Body]) -> int:
    return len([c for m in sent if isinstance(m, p.Actions) for c in m.commands])


async def after_save(
    *answers: str, status: str = "ok", now: p.UiaSnapshot | None = None
) -> tuple[Session, list[p.messages.Body]]:
    """Save was clicked once; ``now`` is the look after it."""
    session, sent = await drive(Scripted(SAVE, *answers))
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status=status))  # type: ignore[arg-type]
    await session.handle(now or snapshot())
    await settle(session)
    return session, sent


async def test_save_is_not_pressed_again_when_nothing_changed_and_the_model_can_finish() -> None:
    session, sent = await after_save(SAVE, DONE)
    assert clicks(sent) == 1
    assert "not sent" in session.history[-1] and "done" in session.history[-1]
    assert isinstance(sent[-1], p.State) and sent[-1].state == "Done" and not sent[-1].failed


async def test_a_model_that_keeps_pressing_save_is_stopped_after_one_press() -> None:
    _, sent = await after_save(SAVE, SAVE, SAVE)
    assert clicks(sent) == 1
    said = [m.text for m in sent if isinstance(m, p.Say)][-1]
    assert said == "I pressed it once; nothing changed after that, so I did not press it again."
    assert isinstance(sent[-1], p.State) and sent[-1].failed


async def test_save_is_pressed_again_when_it_failed_or_the_screen_changed() -> None:
    _, sent = await after_save(SAVE, status="error")
    assert clicks(sent) == 2
    base = snapshot()
    named = base.elements[2].model_copy(update={"value": "Alice"})
    _, sent = await after_save(SAVE, now=base.model_copy(update={"elements": [*base.elements[:2], named]}))
    assert clicks(sent) == 2


async def test_another_button_of_the_same_name_may_be_pressed() -> None:
    base = snapshot()
    twin = base.elements[0].model_copy(update={"eid": "e9", "bounds": (0, 50, 10, 60)})
    two = base.model_copy(update={"elements": [*base.elements, twin]})
    session, sent = await drive(Scripted(SAVE, SAVE.replace("e1", "e9")), two)
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(two)
    await settle(session)
    assert clicks(sent) == 2


async def test_a_button_that_only_contains_such_a_word_may_be_pressed_again() -> None:
    base = snapshot()
    border = base.elements[0].model_copy(update={"name": "Border"})
    look = base.model_copy(update={"elements": [border]})
    session, sent = await drive(Scripted(SAVE, SAVE), look)
    await settle(session)
    await session.handle(p.ActionResult(ref="c1", status="ok"))
    await session.handle(look)
    await settle(session)
    assert clicks(sent) == 2
