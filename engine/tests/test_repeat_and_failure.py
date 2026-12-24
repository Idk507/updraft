"""Live-test findings: typing repeated until timeout, and giving up reported as Done."""

import updraft_protocol as p
from test_engine_session import Scripted, drive, settle, snapshot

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
