"""No replay (docs/proposals/scope-controls.md stage S4): what was sent and may or may not have happened.

Only the host knows what was dispatched, so it keeps this list. The audit log is its memory: a ``dispatch``
record is written before a command runs and the ``command`` record after it carries the same id, so a restart
can rebuild the list. A command is matched by a fingerprint of what it does, never by its element id, which is
new at every look. Typed text is never kept, only its length (INV-9).

The match is exact: the model can reach the same effect another way, and that is not noticed.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from updraft_protocol import Command, Element, UiaSnapshot, rules

from updraft_host.tools import KINDS as TOOL_KINDS

REASON = "this may already have happened"
UNFINISHED = "unfinished: "  # starts the detail of a step that was cut off after it began
RECENT_S = 48 * 3600  # after a restart, only what was sent this recently is remembered
MAX_LINES = 8  # how many the planner is told about, newest last
MAX_RECORD = 65_536  # characters; a longer audit line is skipped, not read into memory
# Doing one of these a second time changes nothing that doing it once did not.
_REPEATABLE_KINDS = frozenset(
    {
        "done",
        "system_info",
        "browse",
        "scroll",
        "make_folder",
        "write_file",
        "open_app",
        "right_click",
        "hover",
        "switch_window",
        "wait",
        "compose_email",
        "list_folder",
        "find_files",
    }
)
_NAVIGATION_KEYS = frozenset(
    {"tab", "shift+tab", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "ctrl+a",
     "ctrl+home", "ctrl+end", "escape", "ctrl+tab", "ctrl+shift+tab", "ctrl+l", "ctrl+f",
     "volumeup", "volumedown", "volumemute", "medianext", "mediaprev", "mediaplaypause"}
)  # fmt: skip


def _keys(command: Command) -> str:
    return str(command.args.get("keys", "")).lower().replace(" ", "")


def safe_to_repeat(command: Command) -> bool:
    if command.kind in _REPEATABLE_KINDS:
        return True
    if command.kind == "press":
        return _keys(command) in _NAVIGATION_KEYS
    if command.kind == "shell":
        line = str(command.args.get("command", "")).strip()
        return rules.READ_ONLY_COMMAND.fullmatch(line) is not None and ".." not in line
    return False


def _control(element: Element | None) -> list[str]:
    if element is None:
        return []
    # Some text boxes are named after what is in them: that is typed text, and typing changes it.
    name = "" if element.value and element.name == element.value else element.name
    return [element.type, name]


def fingerprint(command: Command, snapshot: UiaSnapshot) -> str:
    args = command.args
    parts: list[object] = [command.kind]
    if command.kind in TOOL_KINDS:  # acts on no window, so the app in front does not matter
        parts.append(str(args.get("command", "")).strip())
    else:
        if command.kind == "press":
            element = next((e for e in snapshot.elements if e.focused), None)
        else:
            element = next((e for e in snapshot.elements if e.eid == command.target), None)
        parts += [snapshot.window.process.lower(), *_control(element)]
        if command.kind == "press":
            parts.append(_keys(command))
        elif command.kind == "drag":
            parts += _control(next((e for e in snapshot.elements if e.eid == args.get("to")), None))
        elif command.kind == "type":
            parts += [len(str(args.get("text", ""))), bool(args.get("clear"))]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def unknown(status: str, detail: str, *, heard: bool = True) -> bool:
    """For a command that was sent: is it unclear whether it happened? ``heard`` is False when the result
    came after the task had stopped: then even "ok" is news the planner never got."""
    if status in ("blocked", "error") or detail.startswith(UNFINISHED):
        return True
    return status == "ok" and not heard


class Unsure:
    """Fingerprints of commands that may or may not have happened. Thread-safe: the worker thread reports
    what it sends, the Qt thread what came back."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._marked: dict[str, str] = {}  # fingerprint -> description
        self._earlier: set[str] = set()  # marked before this task: still asked about, not told to the planner
        # Sent, and the task has not heard the outcome:
        # (run, cid) -> fingerprint, description, repeatable, whether it was marked before this run
        self._open: dict[tuple[int, str], tuple[str, str, bool, bool]] = {}
        self.unread: list[str] = []  # audit files that could not be read at start

    def mark(self, mark: str, description: str) -> None:
        with self._lock:
            self._marked.pop(mark, None)  # newest last
            self._marked[mark] = description
            self._earlier.discard(mark)

    def new_task(self) -> None:
        """A new task: what is marked so far is left out of ``lines``. The marks stay, so repeating one of
        those steps still asks."""
        with self._lock:
            self._earlier = set(self._marked)

    def has(self, mark: str) -> bool:
        with self._lock:
            return mark in self._marked

    def resolve(self, mark: str) -> None:
        with self._lock:
            self._marked.pop(mark, None)

    def lines(self) -> list[str]:
        with self._lock:
            told = (text for mark, text in self._marked.items() if mark not in self._earlier)
            return list(dict.fromkeys(told))[-MAX_LINES:]

    def sent(self, key: tuple[int, str], mark: str, description: str, *, repeatable: bool) -> None:
        """A command is on its way. One that was marked only gets here through an approved card, which
        answers the question; if this run of it ends unknown too, it is marked again."""
        with self._lock:
            marked = mark in self._marked
            if not repeatable:
                self.resolve(mark)
            self._open[key] = (mark, description, repeatable, marked)

    def unsent(self, key: tuple[int, str]) -> bool:
        """``key`` was recorded, then refused before any input went out or any process started: this run
        changes nothing. True if the step was already unknown before it, and so still is."""
        with self._lock:
            entry = self._open.pop(key, None)
            if entry is None:
                return False
            mark, description, repeatable, marked = entry
            if repeatable:
                return False
            if marked:
                self._marked[mark] = description  # not ``self.mark``: that would make it this task's
            else:
                self.resolve(mark)  # a stop may have marked it while it was still open
            return marked

    def ended(self, key: tuple[int, str], status: str, detail: str, *, heard: bool) -> bool:
        """The result of ``key``. True if it was sent and nobody can tell whether it happened."""
        with self._lock:
            entry = self._open.pop(key, None)
            if entry is None:
                return False  # it was never sent
            mark, description, repeatable, _ = entry
            lost = unknown(status, detail, heard=heard)
            if not repeatable:
                if lost:
                    self._keep(mark, description)
                else:  # also a late, plain failure: it did not happen after all
                    self.resolve(mark)
            return lost

    def stop(self) -> None:
        """The task stops: whatever was sent and has no result is unknown until one arrives."""
        with self._lock:
            for mark, description, repeatable, _ in self._open.values():
                if not repeatable:
                    self._keep(mark, description)

    def _keep(self, mark: str, description: str) -> None:
        """Mark it unless it is marked: a late word about an earlier task's step does not make it this
        task's."""
        if mark not in self._marked:
            self.mark(mark, description)

    @classmethod
    def load(cls, directory: Path) -> Unsure:
        """After a restart: recent dispatches that have no result, or an unknown one."""
        store = cls()
        oldest = time.time() - RECENT_S
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(oldest))
        waiting: dict[str, tuple[str, str]] = {}  # dispatch id -> fingerprint, description
        for path in sorted(directory.glob("audit-*.jsonl")):
            try:  # nothing in an audit file may stop Updraft from starting
                if path.stat().st_mtime < oldest:
                    continue
                with path.open(encoding="utf-8", errors="replace") as file:
                    whole = True
                    while line := file.readline(MAX_RECORD):
                        if whole and line.endswith("\n"):
                            store._replay(line, since, waiting)
                        whole = line.endswith("\n")  # the rest of a long line is not a record
            except (OSError, RecursionError, MemoryError):
                store.unread.append(path.name)
        for mark, description in waiting.values():
            store.mark(mark, description)
        return store

    def _replay(self, line: str, since: str, waiting: dict[str, tuple[str, str]]) -> None:
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return  # a line cut off by a crash, or nonsense
        if not isinstance(record, dict) or str(record.get("ts", "")) < since:
            return
        event, key = record.get("event"), record.get("dispatch_id")
        if not isinstance(key, str):
            return
        if event == "dispatch" and "fingerprint" in record:  # not there for a step safe to repeat
            mark, description = str(record["fingerprint"]), str(record.get("description"))
            self.resolve(mark)
            # One worker sends commands, so an earlier send of the same step with no result by now was cut
            # off by a crash, and this one replaces it.
            for old in [k for k, (m, _) in waiting.items() if m == mark]:
                del waiting[old]
            waiting[key] = (mark, description)
        elif event == "command" and key in waiting:
            mark, description = waiting.pop(key)
            if record.get("unknown"):
                self.mark(mark, description)
