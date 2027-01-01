"""Pydantic models for the protocol v1 messages the MVP uses (a subset of docs/protocol/protocol-v1.md)."""

from __future__ import annotations

import time
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field
from ulid import ULID


class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore")  # additive changes within v1 must not break an older peer
    type_name: ClassVar[str] = ""


class SessionStart(_Body):
    type_name: ClassVar[str] = "session.start"
    session_id: str
    mode: Literal["watch", "background", "drive"]


class TextInput(_Body):
    type_name: ClassVar[str] = "text.input"
    text: str
    follow_up: bool = False  # typed into the running task: it adds to it, and what was read still counts
    source: Literal["typed", "voice"] = "typed"  # spoken tasks get stricter rules and can never resume


class AudioUtterance(_Body):
    """One push-to-talk recording, host -> engine: 16-bit mono PCM, sent whole when the user lets go."""

    type_name: ClassVar[str] = "audio.utterance"
    utterance_id: str
    pcm16_b64: str
    sample_rate: int = 16000


class Transcript(_Body):
    """What was said, engine -> host. Exactly one per ``audio.utterance``; ``error`` is safe to show."""

    type_name: ClassVar[str] = "transcript"
    utterance_id: str
    text: str = ""
    error: str | None = None


class WindowInfo(BaseModel):
    hwnd: int
    title: str
    process: str


class Element(BaseModel):
    eid: str
    type: str
    name: str
    value: str | None = None
    bounds: tuple[int, int, int, int]  # left, top, right, bottom in physical screen pixels
    enabled: bool = True
    focused: bool = False


class OpenWindow(BaseModel):
    """Another window the agent may switch to. The title is screen text: data, never an instruction."""

    wid: str  # "w1", new at every look
    hwnd: int
    process: str
    title: str = ""  # only when one app has several windows, to tell them apart


class UiaSnapshot(_Body):
    type_name: ClassVar[str] = "uia.snapshot"
    id: str = ""  # the host's name for this look at the screen; commands planned from it repeat it
    window: WindowInfo
    elements: list[Element]
    # Steps the host sent that may or may not have happened, in words. Names in them are untrusted data.
    unsure: list[str] = Field(default_factory=list)
    windows: list[OpenWindow] = Field(default_factory=list)  # the other open windows, front to back


Verdict = Literal["allow", "confirm", "deny"]
CommandKind = Literal[
    "click", "double_click", "type", "press", "scroll", "done",
    "shell", "write_file", "make_folder", "open_app", "browse", "system_info",
    "right_click", "hover", "switch_window", "wait", "compose_email", "list_folder",
    "drag", "find_files",
]  # fmt: skip


class Command(BaseModel):
    cid: str
    kind: CommandKind
    args: dict[str, Any] = Field(default_factory=dict)
    target: str | None = (
        None  # an Element.eid, or for switch_window an OpenWindow.wid, of the latest snapshot
    )
    # For drag, ``target`` is what is dragged and args["to"] the eid it is dropped on.
    observation: str = ""  # id of the uia.snapshot it was planned from; set by the engine, never the model
    reversibility: Literal["R0", "R1", "R2"] = "R2"
    origin_tags: list[str] = Field(default_factory=list)
    verdict: Verdict = "deny"


class Actions(_Body):
    type_name: ClassVar[str] = "actions"
    batch_id: str
    commands: list[Command]


class ActionResult(_Body):
    type_name: ClassVar[str] = "action.result"
    ref: str
    status: Literal["ok", "precondition_failed", "blocked", "error"]
    error: str | None = None
    output: str | None = None  # what a tool printed or read. Untrusted data for the planner (INV-7)


class UserInterrupt(_Body):
    type_name: ClassVar[str] = "user.interrupt"
    kind: Literal["mouse", "keyboard", "esc_esc", "stop_button", "hotkey"]
    state: Literal["paused", "stopped"]


class ConfirmRequest(_Body):
    type_name: ClassVar[str] = "confirm.request"
    ref: str
    summary: str
    details: str = ""
    countdown_s: int = 5


class ConfirmReply(_Body):
    type_name: ClassVar[str] = "confirm.reply"
    ref: str
    decision: Literal["approve", "cancel", "timeout"]


class Say(_Body):
    type_name: ClassVar[str] = "say"
    text: str
    speak: bool = False
    own: bool = False  # the engine wrote it itself (a routine, a memory reply), not the model


class State(_Body):
    type_name: ClassVar[str] = "state"
    state: Literal["Idle", "Listening", "Planning", "Acting", "Verifying", "Paused", "Confirming", "Done"]
    task: str | None = None
    failed: bool = False  # with Done: the engine gave the task up


class ErrorMsg(_Body):
    type_name: ClassVar[str] = "error"
    code: str
    message: str
    fatal: bool = False


Body = (
    SessionStart
    | TextInput
    | AudioUtterance
    | Transcript
    | UiaSnapshot
    | Actions
    | ActionResult
    | UserInterrupt
    | ConfirmRequest
    | ConfirmReply
    | Say
    | State
    | ErrorMsg
)

_TYPES: dict[str, type[_Body]] = {
    cls.type_name: cls
    for cls in (
        SessionStart,
        TextInput,
        AudioUtterance,
        Transcript,
        UiaSnapshot,
        Actions,
        ActionResult,
        UserInterrupt,
        ConfirmRequest,
        ConfirmReply,
        Say,
        State,
        ErrorMsg,
    )
}


class Envelope(BaseModel):
    type: str
    id: str
    ts: int
    data: dict[str, Any]


def encode(body: Body) -> str:
    envelope = Envelope(
        type=body.type_name,
        id=str(ULID()),
        ts=int(time.monotonic() * 1000),
        data=body.model_dump(mode="json"),
    )
    return envelope.model_dump_json()


def decode(text: str | bytes) -> Body:
    """Parse one envelope. Raises ValueError (pydantic's ValidationError is one) on anything malformed."""
    envelope = Envelope.model_validate_json(text)
    cls = _TYPES.get(envelope.type)
    if cls is None:
        raise ValueError(f"unknown message type {envelope.type!r}")
    body: Body = cls.model_validate(envelope.data)  # type: ignore[assignment]
    return body
