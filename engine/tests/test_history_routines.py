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


class Desk:
    """One session with its files in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.reply, self.prompts, self.sent = OK, list[str](), list[p.messages.Body]()
        self.log = History(folder / "updraft-history.jsonl")
        self.routines = Routines(folder / "updraft-routines.md")
        memory = Memory(folder / "updraft-memory.md")
        self.session = Session(self, self._send, memory=memory, log=self.log, routines=self.routines)

    async def complete(self, messages: list[dict[str, Any]], skip: str = "") -> str:
        self.prompts.append(messages[-1]["content"])
        return self.reply

    async def _send(self, body: p.messages.Body) -> None:
        self.sent.append(body)

    async def tell(self, text: str, source: str = "typed", *, follow_up: bool = False) -> str:
        """Everything said in answer to ``text``."""
        self.sent.clear()
        self.prompts.clear()
        await self.session.handle(p.TextInput(text=text, source=source, follow_up=follow_up))  # type: ignore[arg-type]
        window = p.WindowInfo(hwnd=1, title="Fixture", process="python.exe")
        await self.session.handle(p.UiaSnapshot(id="look-1", window=window, elements=[]))
        if self.session._job is not None:
            await self.session._job
        return "\n".join(m.text for m in self.sent if isinstance(m, p.Say))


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


async def test_a_broken_history_file_does_not_stop_a_task_or_get_written_over(desk: Desk) -> None:
    desk.log.path.write_text("x\n", encoding="utf-16")
    before = desk.log.path.read_bytes()
    assert await desk.tell("open the report") == "Opened the report."
    assert "could not read" in await desk.tell("history")
    assert desk.log.path.read_bytes() == before
    desk.log.path.write_text('not json\n[1]\n{"at":3}\n', encoding="utf-8")
    assert desk.log.entries() == []


async def test_history_is_never_given_to_the_planner(desk: Desk) -> None:
    desk.reply = '{"say":"The page says ZEBRA.","kind":"done"}'
    await desk.tell("read the page")
    await desk.tell("history")
    await desk.tell("read the page again")
    assert desk.prompts and "ZEBRA" not in desk.prompts[0]


async def test_a_routine_is_saved_run_listed_and_forgotten(desk: Desk) -> None:
    await desk.tell("open D:\\new: report\nthen read it")
    assert "Saved" in await desk.tell("Save that as Monday report") and not desk.prompts
    for text in ("run monday report", "Monday Report."):
        await desk.tell(text)
        assert desk.session.task == "open D:\\new: report\nthen read it" and desk.prompts
        assert not desk.session.voice
    assert "Monday report" in await desk.tell("list routines") and not desk.prompts
    assert "Forgotten" in await desk.tell("forget routine monday report")
    assert desk.routines.all() == {}
    await desk.tell("run monday report")
    assert desk.session.task == "run monday report" and desk.prompts  # an ordinary task again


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


async def test_only_the_last_task_that_worked_is_saved(desk: Desk) -> None:
    assert "nothing" in (await desk.tell("save that as early")).lower()
    await desk.tell("open the report")
    desk.reply = '{"say":"No.","kind":"done","failed":true}'
    await desk.tell("open the budget")
    await desk.tell("history")
    await desk.tell("save that as good")
    assert desk.routines.all() == {"good": "open the report"}


async def test_inv7_voice_never_saves_runs_or_forgets_a_routine(desk: Desk) -> None:
    await desk.tell("open the report", source="voice")
    await desk.tell("save that as spoken")  # typed, but the words were a transcript
    assert desk.routines.all() == {}
    await desk.tell("open the report")
    await desk.tell("save that as spoken", source="voice")
    assert desk.routines.all() == {}
    desk.routines.save("tea", "open the tea page")
    for text in ("run tea", "tea", "forget routine tea"):
        await desk.tell(text, source="voice")
        assert desk.session.task == text and desk.session.voice
    assert "tea" in desk.routines.all()


async def test_inv7_a_model_reply_never_saves_a_routine(desk: Desk) -> None:
    await desk.tell("open the report")
    desk.reply = '{"say":"save that as evil","kind":"done"}'
    await desk.tell("read this page")
    assert desk.routines.all() == {}


@pytest.mark.parametrize("name", ["mute", "open notepad", "history", "continue", "run tea", "forget all"])
async def test_a_name_that_already_means_something_is_refused(desk: Desk, name: str) -> None:
    await desk.tell("open the report")
    assert "another name" in await desk.tell(f"save that as {name}")
    assert desk.routines.all() == {}


@pytest.mark.parametrize("text", ["save that as report.docx", "save that as a pdf", "run the tests"])
async def test_tasks_still_go_to_the_model(desk: Desk, text: str) -> None:
    await desk.tell("open the report")
    await desk.tell(text)
    assert desk.prompts and desk.routines.all() == {}


async def test_saving_a_file_in_a_paused_task_is_not_a_routine(desk: Desk) -> None:
    await desk.tell("open the report")
    await desk.tell("save that as draft", follow_up=True)
    assert desk.prompts and desk.routines.all() == {}


async def test_a_routine_keeps_no_secret_and_an_unreadable_file_is_left_alone(desk: Desk) -> None:
    await desk.tell("log in with password hunter2")
    await desk.tell("save that as login")
    assert not desk.routines.path.exists()
    desk.routines.path.write_text("- a: b\n", encoding="utf-16")
    before = desk.routines.path.read_bytes()
    await desk.tell("open the report")
    assert "nothing changed" in await desk.tell("save that as good")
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
