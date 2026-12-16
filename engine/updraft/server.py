"""The engine process: a protocol v1 WebSocket server on 127.0.0.1 that plans and gates one task at a time.

The host starts it with the launch token in UPDRAFT_LAUNCH_TOKEN; it prints ``UPDRAFT_ENGINE_PORT <port>``
once it is listening. It never touches Windows, UI Automation or input.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hmac
import os
import sys
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

import updraft_protocol as p
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from updraft import planner
from updraft.providers.nim import NimClient, ProviderError, load_lane
from updraft.safety import gate

MAX_STEPS = 15
MAX_DENIALS = 3

Send = Callable[[p.messages.Body], Awaitable[None]]


class Session:
    """State for one host connection. ``handle`` never waits for the model."""

    def __init__(self, model: planner.Completer, send: Send) -> None:
        self._model = model
        self._send = send
        self.task: str | None = None
        self.history: list[str] = []
        self.tainted = False  # this task has read a web page, so every further step needs the user (INV-7)
        self._reading: set[str] = set()  # cids of commands whose output is untrusted text
        self._active = False
        self._generation = 0
        self._steps = 0
        self._pending: dict[str, str] = {}  # cid -> description, sent to the host and not yet answered
        self._job: asyncio.Task[None] | None = None

    async def handle(self, body: p.messages.Body) -> None:
        match body:
            case p.TextInput(text=text):
                self._cancel()
                resume = text.strip().lower() in {"continue", "resume"} and self.task
                if not resume:
                    self.task, self.history, self.tainted = text, [], False
                self._active, self._steps, self._pending = True, 0, {}
                await self._send(p.State(state="Planning", task=self.task))
            case p.UiaSnapshot():
                if self._active and not self._pending and (self._job is None or self._job.done()):
                    self._job = asyncio.create_task(self._plan(body, self._generation))
            case p.ActionResult(ref=ref, status=status, error=error, output=output):
                what = self._pending.pop(ref, None)
                if ref in self._reading and (output or status == "precondition_failed"):
                    self.tainted = True
                if what is not None:
                    line = f"{what} -> {status}" + (f" ({error})" if error else "")
                    if output:
                        line += "\n<output>\n" + output.replace("</output", "< /output") + "\n</output>"
                    self.history.append(line)
            case p.ConfirmReply(ref=ref, decision=decision):
                if ref in self._pending and decision != "approve":
                    self._cancel()
                    await self._send(p.Say(text="Cancelled. I did not do that."))
                    await self._send(p.State(state="Done", task=self.task))
            case p.UserInterrupt():
                self._cancel()
            case _:
                pass

    def _cancel(self) -> None:
        self._generation += 1
        self._active = False
        self._pending = {}
        if self._job is not None and not self._job.done():
            self._job.cancel()
        self._job = None

    async def _finish(self, text: str) -> None:
        self._active = False
        await self._send(p.Say(text=text))
        await self._send(p.State(state="Done", task=self.task))

    async def _plan(self, snapshot: p.UiaSnapshot, generation: int) -> None:
        task = self.task or ""
        for _ in range(MAX_DENIALS):
            if self._steps >= MAX_STEPS:
                await self._finish(f"Stopped after {MAX_STEPS} steps without finishing.")
                return
            self._steps += 1
            try:
                step = await planner.next_step(self._model, task, self.history, snapshot, f"c{self._steps}")
            except (ProviderError, planner.PlanError) as exc:
                if generation == self._generation:
                    await self._finish(f"I could not plan the next step: {exc}")
                return
            if generation != self._generation:
                return  # the user interrupted or started something else while the model was thinking
            review = gate.review(step.command, snapshot, task, tainted=self.tainted)
            command = review.command
            if command.kind in {"browse", "shell"}:
                self._reading.add(command.cid)
            if command.kind == "done":
                await self._finish(step.say)
                return
            if command.verdict == "deny":
                self.history.append(f"{step.say} -> refused by the safety rules: {review.reason}")
                # Sent only so the host can write it to the audit log (INV-10). The host never runs a deny.
                await self._send(p.Actions(batch_id=f"b{self._steps}", commands=[command]))
                continue
            say = step.say
            if say == command.kind:  # the model left out its description: use the real command instead
                say = " ".join(gate.describe(command, snapshot).split())[:200]
            self._pending[command.cid] = say
            await self._send(p.Say(text=say))
            await self._send(p.Actions(batch_id=f"b{self._steps}", commands=[command]))
            if command.verdict == "confirm":
                await self._send(
                    p.ConfirmRequest(
                        ref=command.cid, summary=gate.describe(command, snapshot), details=review.reason
                    )
                )
            return
        if generation == self._generation:
            await self._finish("I stopped: the safety rules refused everything I tried.")


def _authorised(header: str | None, token: str) -> bool:
    return header is not None and hmac.compare_digest(header.encode(), f"Bearer {token}".encode())


async def run(
    token: str, model: planner.Completer, port: int = 0, ready: Callable[[int], Any] = print
) -> None:
    def check(connection: ServerConnection, request: Any) -> Any:
        if request.path != "/v1" or not _authorised(request.headers.get("Authorization"), token):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "unauthorised\n")
        return None

    async def handler(connection: ServerConnection) -> None:
        async def send(body: p.messages.Body) -> None:
            with contextlib.suppress(ConnectionClosed):
                await connection.send(p.encode(body))

        session = Session(model, send)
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
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(token, model, args.port, lambda p_: print(f"UPDRAFT_ENGINE_PORT {p_}", flush=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
