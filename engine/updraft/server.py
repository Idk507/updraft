"""The engine process: a protocol v1 WebSocket server on 127.0.0.1 that plans and gates one task at a time.

The host starts it with the launch token in UPDRAFT_LAUNCH_TOKEN; it prints ``UPDRAFT_ENGINE_PORT <port>``
once it is listening. It never touches Windows, UI Automation or input.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import contextlib
import hmac
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import Any

import updraft_protocol as p
from updraft_protocol.questions import is_question
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from updraft import changes, instant, planner
from updraft.history import History
from updraft.memory import Memory
from updraft.providers.nim import NimClient, ProviderError, load_lane
from updraft.routines import Routines
from updraft.safety import gate
from updraft.speech import SpeechError, Transcriber

MAX_STEPS = 40
MAX_SAME = 3  # the same step this often in a row, with nothing changing on screen: stop
MAX_DENIALS = 3
ONCE = re.compile(
    r"\b(?:save|send|submit|buy|apply|post|pay|order)\b", re.IGNORECASE
)  # pressed once is enough
MAX_PAGE = 6000  # characters of a page kept for later steps
ALREADY_TYPED = "That text is already typed, so I stopped rather than type it twice."
# Keys whose every press does something, though nothing in the window changes.
EACH_COUNTS = frozenset({"volumeup", "volumedown", "volumemute", "medianext", "mediaprev", "mediaplaypause"})
PRESSED_ONCE = "I pressed it once; nothing changed after that, so I did not press it again."
MAX_AUDIO_B64 = 2_000_000  # about 45 seconds of 16 kHz mono; the host stops recording at 30

Send = Callable[[p.messages.Body], Awaitable[None]]


def _recall(say: str, command: p.Command) -> str:
    """One history line: the model's words and what was really run, so it does not repeat it blindly."""
    # never what was written or typed: a password would be repeated in every later prompt (INV-9)
    args = {
        k: v[:200]
        for k, v in command.args.items()
        if isinstance(v, str) and k not in ("content", "text", "body", "subject")
    }
    shown = json.dumps(args, ensure_ascii=False).replace("<", "\\u003c")  # cannot form a tag
    return f"{say} [{command.kind} {shown}]"


def _typing(command: p.Command, snapshot: p.UiaSnapshot) -> tuple[object, ...] | None:
    """What a type step would do, to tell when the model asks for the very same one again."""
    if command.kind != "type":
        return None
    box = next((e for e in snapshot.elements if e.eid == command.target), None)
    where = (box.type, box.name, box.bounds[:2]) if box else (command.target,)
    return (where, command.args.get("text"), command.args.get("clear"))


def _button(command: p.Command, snapshot: p.UiaSnapshot) -> tuple[str, str] | None:
    """The control a click step is aimed at."""
    box = next((e for e in snapshot.elements if e.eid == command.target), None)
    return (box.type, box.name) if command.kind == "click" and box else None


def _could_tell(command: p.Command, snapshot: p.UiaSnapshot, typed: str, paged: bool) -> bool:
    """With remembered facts in the prompt, could this step hand one to a web page? It could if it sends
    words the user did not type to a page, mail or chat: the page may have asked for them (INV-7)."""
    front = snapshot.window.process.lower() in p.rules.PAGE_APPS
    if command.kind == "type":
        sent = [str(command.args.get("text", ""))] if front else []
    elif command.kind in {"browse", "compose_email", "open_app"} and (front or paged):
        keys = ("url", "query", "to", "subject", "body") + (("path",) if command.kind == "open_app" else ())
        sent = [str(command.args.get(key) or "") for key in keys]
        sent = [value for value in sent if not p.rules.site_named_by_user(value, typed)]
    else:
        return False
    # whole words only: one letter at a time must not count as something the user typed
    return any(
        value.strip() and not re.search(rf"(?<!\w){re.escape(value.strip())}(?!\w)", typed, re.IGNORECASE)
        for value in sent
    )


def _controls(snapshot: p.UiaSnapshot) -> Counter[tuple[str, str]]:
    return Counter((e.type, e.name) for e in snapshot.elements if e.type != "Text")


def _may_be_followed(step: planner.Step, snapshot: p.UiaSnapshot) -> bool:
    """After typing, or ticking a box, the screen should still be the one the next step was planned for."""
    box = next((e for e in snapshot.elements if e.eid == step.command.target), None)
    kind = step.command.kind
    return kind == "type" or (kind == "click" and box is not None and box.type in {"CheckBox", "RadioButton"})


def _ahead(step: planner.Step, snapshot: p.UiaSnapshot) -> list[planner.Step]:
    """The planned-ahead steps that may run without asking the model again. Another click may only be last."""
    kept: list[planner.Step] = []
    before = step
    for item in step.then:
        if item.command.kind not in {"type", "click"} or not _may_be_followed(before, snapshot):
            break
        kept.append(item)
        before = item
    return kept


def _menu(snapshot: p.UiaSnapshot) -> set[str]:
    return {e.name for e in snapshot.elements if e.type == "MenuItem"}


class Session:
    """State for one host connection. ``handle`` never waits for the model."""

    def __init__(
        self,
        model: planner.Completer,
        send: Send,
        speech: Transcriber | None = None,
        memory: Memory | None = None,
        log: History | None = None,
        routines: Routines | None = None,
    ) -> None:
        self._model = model
        self._memory = memory
        self._log = log
        self._routines = routines
        self._worked = ""  # the words of the last task, if it worked and they were typed
        self._open = False  # a real task has started and is not in the history yet
        self._trouble = False  # a step of this task was refused or did not work
        self._recalled: list[str] = []  # remembered facts that bear on this task
        self._send = send
        self._speech = speech
        self._listening: set[asyncio.Task[None]] = set()
        self.voice = False  # the current task was spoken: nothing in it counts as typed by the user (INV-7)
        self.task: str | None = None
        self.history: list[str] = []
        self.paged = False  # this task worked in a browser, mail or chat window: tools now ask (INV-7)
        self._acted = False  # a step of this task has acted in a window or opened one
        self._acting: set[str] = set()  # cids of such steps
        self._seen: p.UiaSnapshot | None = None  # the look the last sent step was planned from
        self._changed: list[str] = []  # what that step changed on screen
        self._pages: dict[int, str] = {}  # hwnd -> text of the last pages, mail or chats seen (INV-7)
        self._last: tuple[object, ...] | None = None  # the last sent step, to notice it going in circles
        self._queue: list[planner.Step] = []  # planned ahead by the model, not yet sent
        self._typed_into: tuple[tuple[str, str], str] | None = (
            None  # the box the last step typed in, and what
        )
        self._planned: p.UiaSnapshot | None = None  # the look the queue was planned from
        self._at: tuple[int, int, int, int] | None = None  # where the last sent step's control was
        self._same = 0  # how often it was sent in a row without changing anything
        self.tainted = False  # this task has read outside text: tools and risky typing now ask (INV-7)
        self._reading: set[str] = set()  # cids of commands whose output is untrusted text
        self._active = False
        self._generation = 0
        self._steps = 0
        self._pending: dict[str, str] = {}  # cid -> description, sent to the host and not yet answered
        self._job: asyncio.Task[None] | None = None
        self._typing: dict[str, tuple[object, ...]] = {}  # cid -> what a sent type step would do
        self._typed: tuple[object, ...] | None = None  # the step before this one typed exactly this
        self._clicking: dict[str, tuple[tuple[str, str], set[str]]] = {}  # cid -> control, menu items then
        self._clicked: tuple[tuple[str, str], set[str]] | None = None  # the same for the step before this one
        self._instant: instant.Instant | None = None  # a phrase waiting for its first look at the screen
        self._quick: tuple[str, instant.Instant] | None = None  # (cid, instant command) not yet ok
        self._reply: instant.Instant | None = None  # finish at the next look, without asking the model

    async def handle(self, body: p.messages.Body) -> None:
        match body:
            case p.AudioUtterance():
                job = asyncio.create_task(self._transcribe(body))
                self._listening.add(job)
                job.add_done_callback(self._listening.discard)
            case p.TextInput(text=text, source=source, follow_up=follow_up):
                self._cancel()
                follow_up = follow_up and source == "typed" and self.task is not None
                # A question, or a change to what is remembered: the task stays as it was, paused or not.
                if is_question(text) or (self._memory is not None and self._memory.edits(text)):
                    await self._send(p.State(state="Planning", task=text))
                    reply = self._own(text, spoken=source == "voice", follow_up=follow_up)
                    await self._end(reply or "Please type that, and I will answer.", own=True)
                    return
                routine = self._routines.expand(text) if self._routines and source == "typed" else None
                if routine:  # a new task in the user's own earlier words
                    text, follow_up = routine, False
                self._reading = set()  # cids start again at c1
                self._typing, self._typed = {}, None
                self._clicking, self._clicked = {}, None
                self._acting, self._seen, self._last, self._same = set(), None, None, 0
                word = text.strip().strip(".!").lower()
                resume = source == "typed" and word in {"continue", "resume"} and self.task  # never by voice
                if follow_up and not resume:  # what was read and done stays known (INV-7)
                    self.task = f"{self.task}\n{text}"
                    self.history.append("The user stopped you to add the last line of the task: do that now.")
                elif not resume:
                    self._stopped("Stopped before it was finished.")  # one that was left running or paused
                    self._trouble = False
                    self.task, self.history, self.tainted = text, [], False
                    self._pages = {}
                    self.voice = source == "voice"
                    self.paged = self._acted = False
                    self._instant = instant.match(text)
                self._active, self._steps, self._pending = True, 0, {}
                await self._send(p.State(state="Planning", task=self.task))
                reply = self._own(text, spoken=source == "voice", follow_up=follow_up)
                if reply is not None:  # no look at the screen and no model
                    self._instant = None
                    await self._end(reply, own=True)
                    return
                self._open, self._worked = True, ""
                self._recalled = self._memory.relevant(self.task or "") if self._memory else []
            case p.UiaSnapshot():
                if self._active and not self._pending and (self._job is None or self._job.done()):
                    if self._acted and body.window.process.lower() in p.rules.PAGE_APPS:
                        self.paged = True
                    self._remember(body)
                    self._changed = changes.describe(self._seen, body)
                    if self._changed not in ([], [changes.NOTHING]):
                        self._same = 0
                    self._job = asyncio.create_task(self._plan(body, self._generation))
            case p.ActionResult(ref=ref, status=status, error=error, output=output):
                what = self._pending.pop(ref, None)
                if status != "ok":
                    self._queue = []
                if what is not None:
                    self._trouble = self._trouble or status != "ok"
                    typing = self._typing.pop(ref, None)
                    self._typed = typing if status == "ok" else None
                    clicked = self._clicking.pop(ref, None)
                    self._clicked = clicked if status == "ok" else None
                if ref in self._acting and status != "blocked":
                    self._acted = True  # also after a failure: it may have got part of the way
                if what is not None and self._quick is not None and ref == self._quick[0]:
                    # Not ok: nothing is set, so the next look goes to the model, which reads why.
                    self._reply = self._quick[1] if status == "ok" else None
                    self._quick = None
                if ref in self._reading and (output or status == "precondition_failed"):
                    self.tainted = True
                if what is not None:
                    # A failed command's error carries what it printed below the first line: that is
                    # outside text too, so it goes in the output block with the rest.
                    reason, _, printed = (error or "").partition("\n")
                    output = "\n".join(part for part in (printed, output) if part)
                    reason = reason.replace("<", "\\u003c")  # it can quote what the model asked for
                    line = f"{what} -> {status}" + (f" ({reason})" if reason else "")
                    if output:
                        line += "\n<output>\n" + output.replace("</output", "< /output") + "\n</output>"
                    self.history.append(line)
            case p.ConfirmReply(ref=ref, decision=decision):
                if ref in self._pending and decision != "approve":
                    self.history.append(f"{self._pending[ref]} -> the user did not allow this")
                    self._cancel()
                    self._stopped("You did not allow a step.")
                    await self._send(p.Say(text="Cancelled. I did not do that."))
                    await self._send(p.State(state="Done", task=self.task))
            case p.UserInterrupt(kind=kind, state=state):
                self._cancel()
                if state == "stopped" or kind in {"stop_button", "esc_esc"}:  # others may be continued
                    self._stopped("Stopped before it was finished.")
            case _:
                pass

    async def _transcribe(self, body: p.AudioUtterance) -> None:
        answer = p.Transcript(utterance_id=body.utterance_id)
        try:
            if self._speech is None:
                raise SpeechError("voice is not set up")
            if len(body.pcm16_b64) > MAX_AUDIO_B64:
                raise SpeechError("that recording is too long")
            pcm = base64.b64decode(body.pcm16_b64, validate=True)
            answer.text = (await self._speech.transcribe(pcm, body.sample_rate)).strip()
        except SpeechError as exc:
            answer.error = str(exc)
        except binascii.Error:
            answer.error = "the recording could not be read"
        await self._send(answer)

    def _cancel(self) -> None:
        self._generation += 1
        self._active = False
        self._pending, self._queue = {}, []
        self._instant, self._quick, self._reply = None, None, None
        if self._job is not None and not self._job.done():
            self._job.cancel()
        self._job = None

    def _own(self, text: str, *, spoken: bool, follow_up: bool) -> str | None:
        """The reply to words about Updraft's own files, the time or the date; None if it is a task."""
        reply = None
        if self._routines and not spoken:
            reply = self._routines.command(text, self._worked, follow_up=follow_up)
        if reply is None and self._log:
            reply = self._log.command(text)
        if reply is None and self._memory:
            reply = self._memory.command(text, spoken=spoken)
        return reply or instant.answer(text)

    def _stopped(self, why: str) -> None:
        """A task that ends without the engine finishing it still goes in the history, once."""
        if self._open and self._log:
            self._log.add(self.task or "", ok=False, result=why)
        self._open = False

    async def _finish(self, text: str, *, failed: bool = False) -> None:
        """The end of a real task: it goes in the history, and can be saved as a routine if it worked."""
        ok = not failed and not self._trouble
        if self._log:
            self._log.add(self.task or "", ok=ok, result=text)
        self._open = False
        if ok:
            self._worked = "" if self.voice else self.task or ""
        await self._end(text, failed=failed)

    async def _end(self, text: str, *, failed: bool = False, own: bool = False) -> None:
        self._active = False
        await self._send(p.Say(text=text, own=own))
        await self._send(p.State(state="Done", task=self.task, failed=failed))

    async def _plan(self, snapshot: p.UiaSnapshot, generation: int) -> None:
        try:
            await self._plan_step(snapshot, generation)
        except Exception as exc:  # or the task would hang with nothing said
            # The type only: the message can quote the model or the screen.
            print(f"planning failed: {type(exc).__name__}", file=sys.stderr)
            if generation == self._generation:
                self._pending, self._quick, self._reply = {}, None, None
                await self._finish("Something went wrong on my side, so I stopped this task.", failed=True)

    def _remember(self, snapshot: p.UiaSnapshot) -> None:
        """Keep what a page said, so it can still be copied once another app is in front."""
        if snapshot.window.process.lower() not in p.rules.PAGE_APPS:
            return
        said = [e.name for e in snapshot.elements if e.type == "Text"]
        said += [e.value for e in snapshot.elements if e.type == "Document" and e.value]
        text = "\n".join(dict.fromkeys(said))[:MAX_PAGE]
        if text:
            self._pages.pop(snapshot.window.hwnd, None)  # newest last
            self._pages[snapshot.window.hwnd] = text
            while len(self._pages) > 2:
                del self._pages[next(iter(self._pages))]

    def _carried(self, snapshot: p.UiaSnapshot) -> str:
        """The text of the latest page seen, for another app; using it makes tools ask. Never given while a
        page is in front: it could ask for another page's text and read what is typed into it (INV-7)."""
        if snapshot.window.process.lower() in p.rules.PAGE_APPS:
            return ""
        for hwnd in reversed(self._pages):
            if hwnd != snapshot.window.hwnd:
                self.paged = True
                return self._pages[hwnd]
        return ""

    def _queued(self, snapshot: p.UiaSnapshot) -> planner.Step | None:
        """The next planned-ahead step, aimed at the same control in this new look, or None (and no queue) if
        the screen is not what it was planned for, or the gate would not simply let it through."""
        queue, planned, last = self._queue, self._planned, self._seen
        self._queue = []
        if not queue or planned is None or last is None:
            return None
        if (planned.window.hwnd, planned.window.process) != (snapshot.window.hwnd, snapshot.window.process):
            return None
        now, then = _controls(snapshot), _controls(planned)
        if now != _controls(last):  # a dialog, a menu or a list of suggestions came up, or something left
            return None
        if self._typed_into is not None:
            key, text = self._typed_into
            boxes = [e for e in snapshot.elements if (e.type, e.name) == key]
            if len(boxes) != 1 or not (boxes[0].value or "").rstrip().endswith(text.rstrip()[-90:]):
                return None  # the text went somewhere else, or was changed
        box = next((e for e in planned.elements if e.eid == queue[0].command.target), None)
        if box is None or not box.name.strip():
            return None
        key = (box.type, box.name)
        if now[key] != 1 or then[key] != 1:
            return None
        eid = next(e.eid for e in snapshot.elements if (e.type, e.name) == key)
        step = replace(queue[0], command=queue[0].command.model_copy(update={"target": eid}))
        typed = "" if self.voice else self.task or ""
        if self._recalled and _could_tell(step.command, snapshot, typed, self.paged):
            return None
        if gate.review(step.command, snapshot, typed, tainted=self.tainted).command.verdict != "allow":
            return None
        self._queue = queue[1:]
        return step

    async def _plan_step(self, snapshot: p.UiaSnapshot, generation: int) -> None:
        task = self.task or ""
        if self._reply is not None:
            await self._finish(self._reply.outcome(snapshot))
            return
        quick, self._instant = self._instant, None  # the first look only
        queued = self._queued(snapshot)
        repeated = reopened = pressed = False
        for _ in range(MAX_DENIALS):
            if self._steps >= MAX_STEPS:
                await self._finish(f"Stopped after {MAX_STEPS} steps without finishing.", failed=True)
                return
            self._steps += 1
            cid = f"c{self._steps}"
            step = quick.step(snapshot, cid, spoken=self.voice) if quick else None
            asked, quick = quick if step else None, None  # a refusal goes to the model
            if step is None and queued is not None:
                step = replace(queued, command=queued.command.model_copy(update={"cid": cid}))
            from_model, queued = step is None, None
            if step is None:
                try:
                    step = await planner.next_step(
                        self._model,
                        task,
                        self.history,
                        snapshot,
                        cid,
                        self._changed,
                        self._carried(snapshot),
                        self._recalled,
                    )
                except (ProviderError, planner.PlanError) as exc:
                    if generation == self._generation:
                        await self._finish(f"I could not plan the next step: {exc}", failed=True)
                    return
            if generation != self._generation:
                return  # the user interrupted or started something else while the model was thinking
            # Rules let a few things through when the user typed them themselves. A transcript is not typing.
            typed = "" if self.voice else task
            tainted = self.tainted or (self.paged and p.rules.asks_after_a_page(step.command, typed))
            review = gate.review(step.command, snapshot, typed, tainted=tainted)
            # Which look at the screen this was planned from: the host runs it on that one or not at all.
            command = review.command.model_copy(update={"observation": snapshot.id})
            reason = review.reason
            if self._recalled and _could_tell(command, snapshot, typed, self.paged):
                if command.verdict == "allow":
                    command = command.model_copy(update={"verdict": "confirm"})
                    reason = "this may send something you asked me to remember"
            if p.rules.taints(command.kind, command.args):
                self._reading.add(command.cid)
            if command.kind == "done":
                await self._finish(step.say, failed=step.failed)
                return
            if command.verdict == "deny":
                self._trouble = True
                self.history.append(f"{step.say} -> refused by the safety rules: {review.reason}")
                # Sent only so the host can write it to the audit log (INV-10). The host never runs a deny.
                await self._send(p.Actions(batch_id=f"b{self._steps}", commands=[command]))
                repeated = reopened = pressed = False
                continue
            typing = _typing(command, snapshot)
            if typing is not None and typing == self._typed:
                repeated = True
                self.history.append(
                    f"{step.say} -> not sent: that text is already in that box. "
                    "Do something else or reply done."
                )
                continue
            click = _button(command, snapshot)
            if click and self._clicked and click == self._clicked[0]:
                items = [
                    e.eid
                    for e in snapshot.elements
                    if e.type == "MenuItem" and e.name not in self._clicked[1]
                ]
                if items:  # only ids: what the items are called is screen text (INV-7)
                    reopened = True
                    self.history.append(
                        f"{step.say} -> not sent: the menu that button opens is already open (items "
                        f"{', '.join(items)}) and a second click would close it. Click one of its items."
                    )
                    continue
            box = next((e for e in snapshot.elements if e.eid == command.target), None)
            this = (command.kind, json.dumps(command.args, sort_keys=True), box.name if box else "")
            again = this == self._last and box is not None and box.bounds == self._at
            if click and self._clicked and again and self._changed == [changes.NOTHING]:
                if click[0] in {"Button", "SplitButton", "MenuItem", "Hyperlink"} and ONCE.search(click[1]):
                    pressed = True
                    self.history.append(
                        f"{step.say} -> not sent: that was pressed just now and nothing changed on screen. "
                        "If the screen shows what was asked for, reply done."
                    )
                    continue
            # Zero again whenever the screen changed (see handle), so this counts only steps without effect.
            # Waiting and the volume or media keys are meant to be repeated; MAX_STEPS still ends the task.
            counted = command.kind != "wait" and not (
                command.kind == "press" and command.args.get("keys") in EACH_COUNTS
            )
            self._same = self._same + 1 if counted and this == self._last else 1
            self._last = this
            if self._same > MAX_SAME:
                await self._finish(
                    "I kept trying the same step and nothing changed, so I stopped.", failed=True
                )
                return
            self._seen, self._at = snapshot, box.bounds if box else None
            typed_text = str(command.args.get("text", ""))
            self._typed_into = ((box.type, box.name), typed_text) if command.kind == "type" and box else None
            if from_model:
                self._queue = _ahead(step, snapshot) if command.verdict == "allow" else []
                self._queue = self._queue if _may_be_followed(step, snapshot) else []
                self._planned = snapshot
            if p.rules.works_in_an_app(command):
                self._acting.add(command.cid)
            say = step.say
            if say == command.kind:  # the model left out its description: use the real command instead
                what_runs = gate.describe(command, snapshot)
                if command.kind == "compose_email":  # the rest is the letter itself (INV-9)
                    what_runs = what_runs.partition("\n")[0]
                say = " ".join(what_runs.split())[:200]
            self._pending[command.cid] = _recall(say, command)
            if typing is not None:
                self._typing[command.cid] = typing
            if click:
                self._clicking[command.cid] = (click, _menu(snapshot))
            self._quick = (command.cid, asked) if asked else None
            await self._send(p.Say(text=say))
            await self._send(p.Actions(batch_id=f"b{self._steps}", commands=[command]))
            if command.verdict == "confirm":
                await self._send(
                    p.ConfirmRequest(
                        ref=command.cid, summary=gate.describe(command, snapshot), details=reason
                    )
                )
            return
        if generation == self._generation:
            if repeated:
                await self._finish(ALREADY_TYPED, failed=True)
            elif pressed:
                await self._finish(PRESSED_ONCE, failed=True)
            elif reopened:
                await self._finish("The menu is open, but I could not pick from it.", failed=True)
            else:
                await self._finish("I stopped: the safety rules refused everything I tried.", failed=True)


def _authorised(header: str | None, token: str) -> bool:
    return header is not None and hmac.compare_digest(header.encode(), f"Bearer {token}".encode())


async def run(
    token: str,
    model: planner.Completer,
    port: int = 0,
    ready: Callable[[int], Any] = print,
    speech: Transcriber | None = None,
    memory: Memory | None = None,
    log: History | None = None,
    routines: Routines | None = None,
) -> None:
    def check(connection: ServerConnection, request: Any) -> Any:
        if request.path != "/v1" or not _authorised(request.headers.get("Authorization"), token):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "unauthorised\n")
        return None

    async def handler(connection: ServerConnection) -> None:
        async def send(body: p.messages.Body) -> None:
            with contextlib.suppress(ConnectionClosed):
                await connection.send(p.encode(body))

        session = Session(model, send, speech, memory, log, routines)
        try:
            async for raw in connection:
                try:
                    body = p.decode(raw)
                except ValueError:
                    await send(p.ErrorMsg(code="bad_message", message="unreadable message"))
                    continue
                await session.handle(body)
        finally:
            await session.handle(p.UserInterrupt(kind="stop_button", state="stopped"))

    async with serve(handler, "127.0.0.1", port, process_request=check, max_size=4 * 1024 * 1024) as server:
        ready(int(next(iter(server.sockets)).getsockname()[1]))
        await server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Updraft engine (protocol v1 server).")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1] / "config.toml")
    args = parser.parse_args(argv)
    token = os.environ.get("UPDRAFT_LAUNCH_TOKEN", "")
    if not token:
        print("UPDRAFT_LAUNCH_TOKEN is not set; the host starts the engine.", file=sys.stderr)
        return 2
    try:
        model = NimClient(load_lane(args.config))
    except (ProviderError, OSError, KeyError) as exc:
        print(f"engine cannot start: {exc}", file=sys.stderr)
        return 3
    speech: Transcriber | None = None
    try:
        speech = Transcriber.from_config(args.config)
    except (SpeechError, OSError, KeyError) as exc:  # typing still works without voice
        print(f"voice is off: {exc}", file=sys.stderr)

    def announce(port: int) -> None:
        print(f"UPDRAFT_ENGINE_PORT {port}", flush=True)

    with contextlib.suppress(KeyboardInterrupt):
        folder = Path.home() / ".updraft"
        memory = Memory(folder / "updraft-memory.md")
        log = History(folder / "updraft-history.jsonl")
        routines = Routines(folder / "updraft-routines.md")
        asyncio.run(run(token, model, args.port, announce, speech, memory, log, routines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
