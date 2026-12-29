"""Task history and saved routines: answered without the model, written only by finished tasks and typing."""

from pathlib import Path
from typing import Any

import pytest
import updraft_protocol as p
from updraft.history import MAX_ENTRIES, History
from updraft.memory import Memory
from updraft.routines import Routines
from updraft.server import Session

OK = '{"say":"Opened the report.","kind":"done"}'
CLICK = '{"say":"Pressing it","kind":"click","target":"e1"}'


class Desk:
    """One session with its files in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.reply, self.prompts, self.sent = OK, list[str](), list[p.messages.Body]()
        self.replies = list[str]()  # said first, before ``reply``
        self.log = History(folder / "updraft-history.jsonl")
        self.routines = Routines(folder / "updraft-routines.md")
        memory = Memory(folder / "updraft-memory.md")
        self.session = Session(self, self._send, memory=memory, log=self.log, routines=self.routines)

    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        self.prompts.append(messages[-1]["content"])
        return self.replies.pop(0) if self.replies else self.reply

    async def _send(self, body: p.messages.Body) -> None:
        self.sent.append(body)

    async def tell(self, text: str, source: str = "typed", *, follow_up: bool = False) -> str:
        """Everything said in answer to ``text``."""
        self.sent.clear()
        self.prompts.clear()
        await self.session.handle(p.TextInput(text=text, source=source, follow_up=follow_up))  # type: ignore[arg-type]
        await self.look()
        return "\n".join(m.text for m in self.sent if isinstance(m, p.Say))

    async def look(self) -> None:
        window = p.WindowInfo(hwnd=1, title="Fixture", process="python.exe")
        button = p.Element(eid="e1", type="Button", name="One", bounds=(0, 0, 9, 9))
        await self.session.handle(p.UiaSnapshot(id="look-1", window=window, elements=[button]))
        if self.session._job is not None:
            await self.session._job


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


async def test_finished_tasks_are_listed_and_found_without_the_model(desk: Desk) -> None:
    await desk.tell("open the sales report")
    desk.reply = '{"say":"No such file.","kind":"done","failed":true}'
    await desk.tell("open the budget")
    for ask in ("history", "What did you do today?"):
        said = await desk.tell(ask)
        assert "open the sales report" in said and "Opened the report." in said
        assert "failed" in said and not desk.prompts
    said = await desk.tell("find in history SALES")
    assert "sales report" in said and "budget" not in said and not desk.prompts
    assert len(desk.log.entries()) == 2  # the questions themselves are not tasks


async def test_today_leaves_out_older_tasks(desk: Desk) -> None:
    desk.log.path.write_text('{"at":"2020-01-01T10:00:00","task":"old one","ok":true,"result":"x"}\n')
    assert "old one" not in await desk.tell("what did you do today")
    assert "old one" in await desk.tell("history")


async def test_history_keeps_no_secrets_and_is_capped(desk: Desk) -> None:
    await desk.tell("log in with password hunter2")
    assert desk.log.entries() == []
    desk.log.add("read my card", ok=True, result="It is 4111 1111 1111 1111")
    assert "4111" not in desk.log.path.read_text(encoding="utf-8") and len(desk.log.entries()) == 1
    for n in range(MAX_ENTRIES + 5):
        desk.log.add(f"task {n}", ok=True, result="done")
    assert len(desk.log.entries()) == MAX_ENTRIES
    assert desk.log.entries()[-1].task == f"task {MAX_ENTRIES + 4}"


async def test_one_bad_byte_costs_one_line_of_the_history_at_most(desk: Desk) -> None:
    await desk.tell("open the budget")
    with desk.log.path.open("ab") as file:
        file.write(b"\xff not json\n")
    await desk.tell("open the report")
    assert [entry.task for entry in desk.log.entries()] == ["open the budget", "open the report"]
    assert "open the budget" in await desk.tell("history")


async def test_a_history_that_cannot_be_read_does_not_stop_a_task(desk: Desk) -> None:
    desk.log.path.write_text('not json\n[1]\n{"at":3}\n', encoding="utf-8")
    assert desk.log.entries() == []
    desk.log.path.unlink()
    desk.log.path.mkdir()
    assert await desk.tell("open the report") == "Opened the report."
    assert "could not read" in await desk.tell("history")


async def test_a_history_search_may_say_for(desk: Desk) -> None:
    await desk.tell("open the sales report")
    assert "sales report" in await desk.tell("search in history for sales") and not desk.prompts


@pytest.mark.parametrize("status", ["error", "blocked", "precondition_failed"])
async def test_a_task_with_a_step_that_did_not_work_is_not_ok(desk: Desk, status: str) -> None:
    desk.reply = CLICK
    await desk.tell("press it")
    await desk.session.handle(p.ActionResult(ref="c1", status=status))  # type: ignore[arg-type]
    desk.reply = OK
    await desk.look()
    assert [entry.ok for entry in desk.log.entries()] == [False]
    assert "nothing" in (await desk.tell("save that as routine good")).lower()
    await desk.tell("open the report")  # the next task starts clean
    assert [entry.ok for entry in desk.log.entries()] == [False, True]


async def test_a_task_with_a_refused_step_is_not_ok(desk: Desk) -> None:
    desk.replies = ['{"say":"Opening Run","kind":"press","keys":"win+r"}']
    await desk.tell("open the report")
    assert [entry.ok for entry in desk.log.entries()] == [False]
    assert "nothing" in (await desk.tell("save that as routine good")).lower()


async def test_a_declined_card_is_logged_once_as_not_ok(desk: Desk) -> None:
    desk.reply = '{"say":"x","kind":"shell","command":"Remove-Item a.txt"}'
    await desk.tell("tidy up")
    await desk.session.handle(p.ConfirmReply(ref="c1", decision="cancel"))
    await desk.session.handle(p.UserInterrupt(kind="stop_button", state="paused"))  # as the host does
    assert [(entry.task, entry.ok) for entry in desk.log.entries()] == [("tidy up", False)]


async def test_a_stopped_task_is_logged_and_a_paused_one_only_once_it_is_left(desk: Desk) -> None:
    desk.reply = CLICK
    await desk.tell("press it")
    await desk.session.handle(p.UserInterrupt(kind="stop_button", state="paused"))
    assert [(entry.task, entry.ok) for entry in desk.log.entries()] == [("press it", False)]
    await desk.tell("press the other")
    await desk.session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    assert len(desk.log.entries()) == 1  # it may still be continued
    assert "press the other" not in await desk.tell("history")  # asking does not end the paused task
    assert len(desk.log.entries()) == 1
    await desk.session.handle(p.UserInterrupt(kind="stop_button", state="stopped"))
    assert len(desk.log.entries()) == 2


async def test_a_paused_task_that_is_continued_is_logged_once(desk: Desk) -> None:
    desk.reply = CLICK
    await desk.tell("press it")
    await desk.session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    desk.reply = OK
    await desk.tell("continue")
    assert [(entry.task, entry.ok) for entry in desk.log.entries()] == [("press it", True)]


@pytest.mark.parametrize("ask", ["history", "list routines", "remember that I like tea", "what time is it"])
async def test_only_replies_made_without_the_model_are_marked_own(desk: Desk, ask: str) -> None:
    await desk.tell(ask)
    assert [m.own for m in desk.sent if isinstance(m, p.Say)] == [True]
    await desk.tell("open the report")
    assert [m.own for m in desk.sent if isinstance(m, p.Say)] == [False]


async def test_history_is_never_given_to_the_planner(desk: Desk) -> None:
    desk.reply = '{"say":"The page says ZEBRA.","kind":"done"}'
    await desk.tell("read the page")
    await desk.tell("history")
    await desk.tell("read the page again")
    assert desk.prompts and "ZEBRA" not in desk.prompts[0]


async def test_a_routine_is_saved_run_listed_and_forgotten(desk: Desk) -> None:
    await desk.tell("open D:\\new: report\nthen read it")
    assert "Saved" in await desk.tell("Save that as routine Monday report") and not desk.prompts
    for text in ("run monday report", "Monday Report."):
        await desk.tell(text)
        assert desk.session.task == "open D:\\new: report\nthen read it" and desk.prompts
        assert not desk.session.voice
    assert "Monday report" in await desk.tell("list routines") and not desk.prompts
    assert "Forgotten" in await desk.tell("forget routine monday report")
    assert desk.routines.all() == {}
    await desk.tell("run monday report")
    assert desk.session.task == "run monday report" and desk.prompts  # an ordinary task again


@pytest.mark.parametrize(
    "text",
    [
        "save that as routine tea",
        "save that as a routine called tea",
        "Save that as my tea routine.",
        "please save routine tea",
    ],
)
async def test_the_ways_to_save_a_routine(desk: Desk, text: str) -> None:
    await desk.tell("open the tea page")
    assert "run tea" in await desk.tell(text) and not desk.prompts
    assert desk.routines.all() == {"tea": "open the tea page"}


async def test_a_routine_starts_a_new_task_even_when_one_was_paused(desk: Desk) -> None:
    desk.routines.save("tea", "open the tea page")
    await desk.tell("open the report")
    await desk.tell("run tea", follow_up=True)
    assert desk.session.task == "open the tea page"


async def test_a_routine_goes_through_the_gate(desk: Desk) -> None:
    desk.routines.save("tidy", "tidy up")
    desk.reply = '{"say":"x","kind":"shell","command":"Remove-Item a.txt"}'
    await desk.tell("run tidy")
    [command] = [c for m in desk.sent if isinstance(m, p.Actions) for c in m.commands]
    assert command.verdict == "confirm"


async def test_a_task_that_failed_or_was_stopped_leaves_nothing_to_save(desk: Desk) -> None:
    assert "nothing" in (await desk.tell("save that as routine early")).lower()
    await desk.tell("open the report")
    desk.reply = '{"say":"No.","kind":"done","failed":true}'
    await desk.tell("open the budget")
    await desk.tell("history")
    assert "nothing" in (await desk.tell("save that as routine good")).lower()
    desk.reply = OK
    await desk.tell("open the report")
    await desk.tell("history")  # a question is not a task
    desk.reply = CLICK
    await desk.tell("press it")
    await desk.session.handle(p.UserInterrupt(kind="stop_button", state="paused"))
    assert "nothing" in (await desk.tell("save that as routine good")).lower()
    assert desk.routines.all() == {}


async def test_inv7_voice_never_saves_runs_or_forgets_a_routine(desk: Desk) -> None:
    await desk.tell("open the report", source="voice")
    await desk.tell("save that as routine spoken")  # typed, but the words were a transcript
    assert desk.routines.all() == {}
    await desk.tell("open the report")
    await desk.tell("save that as routine spoken", source="voice")
    assert desk.routines.all() == {}
    desk.routines.save("tea", "open the tea page")
    for text in ("run tea", "tea", "forget routine tea"):
        await desk.tell(text, source="voice")
        assert desk.session.task == text and desk.session.voice
    assert "tea" in desk.routines.all()


async def test_inv7_a_model_reply_never_saves_a_routine(desk: Desk) -> None:
    await desk.tell("open the report")
    desk.reply = '{"say":"save that as routine evil","kind":"done"}'
    await desk.tell("read this page")
    assert desk.routines.all() == {}


@pytest.mark.parametrize("name", ["mute", "open notepad", "history", "continue", "run tea", "forget all"])
async def test_a_name_that_already_means_something_is_refused(desk: Desk, name: str) -> None:
    await desk.tell("open the report")
    assert "another name" in await desk.tell(f"save that as routine {name}")
    assert desk.routines.all() == {}


@pytest.mark.parametrize(
    "text",
    [
        "save that as report.docx",
        "save that as a pdf",
        "save that as pdf file",
        "save that as my new resume",
        "save that as draft",
        "run the tests",
    ],
)
async def test_tasks_still_go_to_the_model(desk: Desk, text: str) -> None:
    await desk.tell("open the report")
    await desk.tell(text)
    assert desk.prompts and desk.routines.all() == {}


async def test_saving_a_file_in_a_paused_task_is_not_a_routine(desk: Desk) -> None:
    await desk.tell("open the report")
    await desk.tell("save that as routine draft", follow_up=True)
    assert desk.prompts and desk.routines.all() == {}


async def test_a_routine_keeps_no_secret_and_an_unreadable_file_is_left_alone(desk: Desk) -> None:
    await desk.tell("log in with password hunter2")
    await desk.tell("save that as routine login")
    assert not desk.routines.path.exists()
    desk.routines.path.write_text("- a: b\n", encoding="utf-16")
    before = desk.routines.path.read_bytes()
    await desk.tell("open the report")
    assert "nothing changed" in await desk.tell("save that as routine good")
    assert desk.routines.path.read_bytes() == before


@pytest.mark.parametrize("file", ["updraft-history.jsonl", "updraft-routines.md"])
def test_inv7_no_step_reaches_the_two_files(file: str) -> None:
    def verdict(kind: str, args: dict[str, Any], title: str = "Save as", value: str = "") -> str:
        box = p.Element(
            eid="e1", type="Edit", name="File name:", value=value, bounds=(0, 0, 9, 9), enabled=True
        )
        window = p.WindowInfo(hwnd=1, title=title, process="notepad.exe")
        other = p.OpenWindow(wid="w1", hwnd=2, title=f"{file} - Notepad", process="notepad.exe")
        snapshot = p.UiaSnapshot(id="1", window=window, elements=[box], windows=[other])
        target = "w1" if kind == "switch_window" else "e1"
        command = p.Command(cid="c1", kind=kind, args=args, target=target)  # type: ignore[arg-type]
        return p.rules.review(command, snapshot, f"read {file}").command.verdict

    assert verdict("shell", {"command": f"Get-Content {file}"}) == "deny"
    assert verdict("shell", {"command": f"Set-Content ~\\.updraft\\{file} x"}) == "deny"
    assert verdict("write_file", {"path": file, "content": "x"}) == "deny"
    assert verdict("open_app", {"app": "notepad", "path": file}) == "deny"
    assert verdict("type", {"text": file}) == "deny"
    assert verdict("type", {"text": file[6:]}, value=file[:6]) == "deny"
    assert verdict("click", {}, value=file) == "deny"
    assert verdict("type", {"text": "x"}, title=f"{file} - Notepad") == "deny"
    assert verdict("switch_window", {}) == "deny"


def test_notes_in_the_routines_file_are_kept(tmp_path: Path) -> None:
    store = Routines(tmp_path / "updraft-routines.md")
    store.path.write_text("# my notes\n- old: open notepad\n  and type hi\nloose line\n", encoding="utf-8")
    store.save("monday", "open my mail")
    store.command("forget routine old", "")
    assert store.path.read_text(encoding="utf-8") == "# my notes\nloose line\n- monday: open my mail\n"


@pytest.mark.parametrize("follow_up", [False, True])
async def test_a_question_while_paused_leaves_the_task_as_it_was(desk: Desk, follow_up: bool) -> None:
    desk.reply = CLICK
    await desk.tell("press one")
    await desk.session.handle(p.UserInterrupt(kind="mouse", state="paused"))
    await desk.tell("history", follow_up=follow_up)
    assert desk.session.task == "press one" and not desk.log.entries()
    desk.reply = OK
    await desk.tell("continue")
    assert "history" not in desk.prompts[0]
    assert [e.task for e in desk.log.entries()] == ["press one"]


@pytest.mark.parametrize("asked", [("what time is it!?", "typed"), ("list routines", "voice")])
async def test_inv4_words_the_host_takes_as_a_question_never_become_the_task(
    desk: Desk, asked: tuple[str, str]
) -> None:
    await desk.tell("open the report")
    assert await desk.tell(*asked)
    assert desk.session.task == "open the report" and not desk.prompts


async def test_inv4_a_question_with_no_task_yet_does_not_become_the_task(desk: Desk) -> None:
    assert await desk.tell("what time is it!?")
    assert desk.session.task is None and not desk.prompts


def test_inv7_a_routine_cannot_take_the_name_of_undo(tmp_path: Path) -> None:
    assert "already means something" in Routines(tmp_path / "r.md").save("undo", "delete things")
