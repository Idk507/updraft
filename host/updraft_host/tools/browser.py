"""Two ways to use Chrome.

``browse`` and ``search`` read pages in a Chrome window of Updraft's own through the DevTools protocol (ADR
0008). It uses a separate profile folder under ``~/.updraft``, so it has none of the user's logins, cookies,
history or saved passwords.

``open_own`` opens a page in the user's own Chrome, with their logins (ADR 0016). Nothing is read from it
here: it is then worked like any other app, control by control, through the gate.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect
from websockets.sync.connection import Connection

PROFILE = Path.home() / ".updraft" / "chrome-profile"
LOAD_TIMEOUT_S = 25.0
SETTLE_S = 1.5
_READ = (
    "JSON.stringify([document.readyState, location.href, document.title,"
    " (document.body ? document.body.innerText : '').slice(0, 6000)])"
)
# The debugging port is on localhost; a system proxy must never see these requests.
_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BrowserError(RuntimeError):
    pass


SEARCH_ENGINES = ("https://www.bing.com/search?q=", "https://duckduckgo.com/?q=")
_HUMAN_CHECK = re.compile(
    r"captcha|verify (that )?you are (a )?human|are you a robot|unusual traffic|one last step|"
    r"complete the following challenge",
    re.IGNORECASE,
)


def is_human_check(page: str) -> bool:
    return bool(_HUMAN_CHECK.search(page[:1500]))


def search(query: str, check: Callable[[], None]) -> str:
    """Search the web. If one search engine asks whether we are human, it is left alone (we never answer
    those) and the next engine is tried."""
    for engine in SEARCH_ENGINES:
        page = browse(engine + urllib.parse.quote_plus(query), check)
        if not is_human_check(page):
            return page
    raise BrowserError("both search engines asked for a human check. Try again in a few minutes")


def _chrome_exe() -> str:
    candidates = [
        Path(os.environ.get(var, "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    ]
    found = next((str(c) for c in candidates if c.is_file()), None) or shutil.which("chrome")
    if not found:
        raise BrowserError("Google Chrome does not seem to be installed")
    return found


def _running_port() -> int | None:
    try:
        port = int((PROFILE / "DevToolsActivePort").read_text().splitlines()[0])
        with _HTTP.open(f"http://127.0.0.1:{port}/json/version", timeout=2):
            return port
    except (OSError, ValueError, IndexError):
        return None


def _ensure(check: Callable[[], None]) -> int:
    port = _running_port()
    if port is not None:
        return port
    PROFILE.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        (PROFILE / "DevToolsActivePort").unlink()
    subprocess.Popen(  # noqa: S603 - fixed argv
        [
            _chrome_exe(),
            f"--user-data-dir={PROFILE}",
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ]
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        check()
        port = _running_port()
        if port is not None:
            return port
        time.sleep(0.2)
    raise BrowserError("Chrome did not start in time")


def _new_tab(port: int, url: str) -> dict[str, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(url, safe='')}", method="PUT"
    )
    with _HTTP.open(request, timeout=3) as response:
        tab: dict[str, Any] = json.load(response)
    return tab


def open_own(url: str = "") -> None:
    """A new tab (or a window, without a page) in the user's own Chrome."""
    argv = [_chrome_exe()]
    if profile := os.environ.get("UPDRAFT_CHROME_PROFILE"):  # tests use a throwaway one, never the user's
        argv += [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"]
    # "--" ends the options, so an address can never be read as one
    subprocess.Popen([*argv, "--", url] if url else argv)  # noqa: S603 - argv list, no shell


def compose_address(service: str, to: str, subject: str, body: str) -> str:
    """The page where Gmail or Outlook shows a filled-in draft. Opening it sends nothing."""
    if service == "gmail":
        page, fields = "https://mail.google.com/mail/", {"view": "cm", "fs": "1", "to": to, "su": subject}
    else:
        page, fields = "https://outlook.live.com/mail/0/deeplink/compose", {"to": to, "subject": subject}
    return f"{page}?{urllib.parse.urlencode({**fields, 'body': body}, quote_via=urllib.parse.quote)}"


def _evaluate(socket: Connection, number: int, check: Callable[[], None]) -> Any:
    params = {"expression": _READ, "returnByValue": True}
    socket.send(json.dumps({"id": number, "method": "Runtime.evaluate", "params": params}))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        check()  # never wait long without asking whether we have been paused (INV-2)
        try:
            reply = json.loads(socket.recv(timeout=0.3))
        except TimeoutError:
            continue
        if reply.get("id") == number:
            return reply.get("result", {}).get("result", {}).get("value")
    return None


def _close_tab(port: int, tab_id: str) -> None:
    with contextlib.suppress(OSError):
        _HTTP.open(f"http://127.0.0.1:{port}/json/close/{tab_id}", timeout=2).close()


def browse(url: str, check: Callable[[], None]) -> str:
    """Open ``url`` in a new tab, wait for it to load and return its address, title and visible text."""
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        raise BrowserError("only http and https pages can be opened")
    port = _ensure(check)
    check()
    tab = _new_tab(port, url)
    with contextlib.suppress(OSError):
        _HTTP.open(f"http://127.0.0.1:{port}/json/activate/{tab['id']}", timeout=2).close()
    best = ""
    try:
        with connect(tab["webSocketDebuggerUrl"], proxy=None, max_size=8 * 1024 * 1024) as socket:
            deadline = time.monotonic() + LOAD_TIMEOUT_S
            loaded_at: float | None = None
            number = 0
            while time.monotonic() < deadline:
                check()
                number += 1
                value = _evaluate(socket, number, check)
                if isinstance(value, str):
                    ready, address, title, text = json.loads(value)
                    if address != "about:blank":
                        best = f"address: {address}\ntitle: {title}\n\n{text}"
                        if ready == "complete":
                            loaded_at = loaded_at or time.monotonic()
                            if time.monotonic() - loaded_at >= SETTLE_S and text.strip():
                                return best
                time.sleep(0.3)
    except (WebSocketException, ValueError) as exc:
        raise BrowserError(f"I could not read the page ({type(exc).__name__})") from exc
    except BaseException:  # paused or stopped: a page must not keep loading and running scripts
        _close_tab(port, str(tab["id"]))
        raise
    if not best:
        raise BrowserError("the page did not load")
    return best
