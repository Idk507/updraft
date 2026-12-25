"""Local audit log (INV-10): one JSON object per line. Never typed text, frames or keys (INV-9)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from updraft_protocol import Command, Element

from updraft_host.tools import redact


class AuditLog:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"audit-{time.strftime('%Y-%m-%d')}.jsonl"
        self._lock = threading.Lock()

    def write(self, event: str, origin: str, **fields: Any) -> None:
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, "origin": origin, **fields}
        with self._lock, self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def command(
        self, command: Command, element: Element | None, status: str, detail: str = "", **extra: Any
    ) -> None:
        args = dict(command.args)
        for private in ("text", "content", "subject", "body"):
            if private in args:
                args[private] = f"<{len(str(args[private]))} characters>"
        args = {k: redact(v) if isinstance(v, str) else v for k, v in args.items()}
        self.write(
            "command",
            "agent",
            cid=command.cid,
            kind=command.kind,
            args=args,
            verdict=command.verdict,
            target=None if element is None else {"type": element.type, "name": redact(element.name)[:200]},
            status=status,
            detail=detail,
            **extra,
        )
