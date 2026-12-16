"""Rule-based safety gate (INV-4, INV-5, INV-7). Rules only; there is no model score that could override them.

Both processes run it: the engine before it proposes a command, and the host again before it acts.
``review`` takes the planner's proposed command plus the snapshot it was planned from and returns the command
with ``verdict`` and ``reversibility`` filled in by the rules. Whatever verdict the model claimed is ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from updraft_protocol.messages import Command, Element, UiaSnapshot, Verdict

# INV-5: words on a control that mean the action cannot be taken back.
IRREVERSIBLE = re.compile(
    r"\b(send|delete|remove|erase|discard|trash|buy|purchase|order|pay|checkout|publish|post|share|transfer|"
    r"submit|install|uninstall|reset|format|overwrite|replace all|sign|confirm|apply|ok|yes|don'?t save)\b",
    re.IGNORECASE,
)
# INV-7: typed values that could become a URL, path, address, script or amount.
RISKY_VALUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a web address", re.compile(r"(https?://|\bwww\.)\S+", re.IGNORECASE)),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("a file path", re.compile(r"([a-zA-Z]:\\|\\\\|%\w+%|\.\.[\\/])\S*")),
    ("an amount of money", re.compile(r"([$€£₹]\s?\d|\b\d+(\.\d+)?\s?(usd|inr|eur|rs)\b)", re.IGNORECASE)),
    (
        "a command or script",
        re.compile(r"\b(powershell|cmd(\.exe)?|curl|invoke-|rm |del |reg add)", re.IGNORECASE),
    ),
)

SAFE_KEYS = frozenset(
    {
        "enter", "tab", "shift+tab", "backspace", "delete", "space", "up", "down", "left", "right",
        "home", "end", "pageup", "pagedown", "ctrl+a", "ctrl+z", "ctrl+y", "ctrl+end", "ctrl+home",
    }
)  # fmt: skip
CONFIRM_KEYS = frozenset({"ctrl+s", "ctrl+enter", "ctrl+n"})
MAX_TEXT = 2000
MAX_COMMAND = 800  # a command must fit on the review card: what the user approves is what runs
MAX_FILE = 100_000

# The only terminal commands that run without asking: one listing or reading cmdlet, with plain relative
# arguments. No pipes, separators, variables, quotes, drive letters or parent folders can match this.
READ_ONLY_COMMAND = re.compile(
    r"(?:Get-ChildItem|dir|ls|Get-Location|pwd|Get-Date|Test-Path|Get-Content|cat|type)"
    # No argument may start with a slash: that would be a drive root or a network share.
    r"(?:[ ]+[A-Za-z0-9_.-][A-Za-z0-9_.\\/-]*)*",
    re.IGNORECASE,
)
# The only kinds of file that are created without asking. Anything else might run when opened.
PLAIN_SUFFIXES = (".txt", ".md", ".csv", ".json", ".py", ".toml", ".yaml", ".yml", ".log")
MAX_COMMAND_LINES = 12
# Characters that make a command look different from what it is: controls, bidi overrides, zero-width marks,
# Unicode line separators, and a bare carriage return.
HIDING_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
SYSTEM_TOPICS = frozenset({"performance", "storage"})
# INV-9: ways a command can read the saved API key or Updraft's own settings. Refused outright, so there is no
# card to approve by mistake. Second line of defence: the key is also kept out of every command's environment.
STORED_SECRETS = re.compile(
    r"\b(cmdkey|vaultcmd|CredRead\w*|CredEnumerate\w*|Get-StoredCredential|PasswordVault|keyring|win32cred)\b"
    r"|NVIDIA_API_KEY"
    r"|\bupdraf~\d"  # the folder's 8.3 short name
    r"|\.upd\w*[*?]"  # a wildcard that would match the folder
    r"|(?:^|[\\/'\"\s~=(,;])\.updraft(?=$|[\\/'\"\s),;*])",
    re.IGNORECASE,
)
KNOWN_APPS = frozenset({"vscode", "chrome", "notepad", "calculator", "paint", "explorer"})
_ORDER: dict[Verdict, int] = {"allow": 0, "confirm": 1, "deny": 2}


def stricter(a: Verdict, b: Verdict) -> Verdict:
    return a if _ORDER[a] >= _ORDER[b] else b


def plain_relative(path: str) -> bool:
    """True for a path that stays inside the work folder as written. The host also resolves it on disk."""
    if not path or re.search(r'[:%$~*?"<>|\x00-\x1f]', path) or path[0] in "\\/":
        return False
    parts = re.split(r"[\\/]+", path)
    return all(part not in {"", ".."} and not part.endswith((" ", "..")) for part in parts)


@dataclass(frozen=True)
class Review:
    command: Command
    reason: str


def _result(command: Command, verdict: str, reversibility: str, reason: str) -> Review:
    updated = command.model_copy(update={"verdict": verdict, "reversibility": reversibility})
    return Review(updated, reason)


def _element(snapshot: UiaSnapshot, eid: str | None) -> Element | None:
    return next((e for e in snapshot.elements if e.eid == eid), None)


def _wrapped(text: str, width: int = 64) -> str:
    """Break long lines so that the whole command is on the card: a label cannot wrap text without spaces."""
    rows = []
    for line in text.split("\n"):
        rows += [line[i : i + width] for i in range(0, len(line), width)] or [""]
    return "\n".join(rows)


def describe(command: Command, snapshot: UiaSnapshot) -> str:
    """What the review pill shows. Built from the command and the control it will hit, never from the model's
    own description, so a model that says "Click Save" while clicking Delete is shown
    as clicking Delete (INV-5).
    """
    args = command.args
    match command.kind:
        case "system_info":
            return f"Look at this laptop's {args.get('topic', '')} (reads only)"
        case "shell":
            return "Run in the terminal:\n" + _wrapped(str(args.get("command", "")))
        case "write_file":
            content = str(args.get("content", ""))
            shown = content if len(content) <= 400 else content[:397] + "..."
            return f"Write the file {args.get('path', '')} ({len(content)} characters):\n{shown}"
        case "make_folder":
            return f"Create the folder {args.get('path', '')}"
        case "open_app":
            path = str(args.get("path") or "")
            return f"Open the app {args.get('app', '')}" + (f" with {path}" if path else "")
        case "browse":
            if args.get("url"):
                return f"Open this page in Chrome:\n{str(args['url'])[:500]}"
            return f"Search the web in Chrome for:\n{str(args.get('query', ''))[:500]}"
        case _:
            pass
    if command.kind == "press":
        focused = next((e for e in snapshot.elements if e.focused), None)
        where = f" with {focused.name[:60]!r} focused" if focused is not None and focused.name else ""
        return f"Press {command.args.get('keys', '')}{where}"
    element = _element(snapshot, command.target)
    name = "an unknown control" if element is None else f"{element.type} {element.name[:60]!r}"
    if command.kind == "type":
        text = str(command.args.get("text", ""))
        shown = text if len(text) <= 120 else text[:117] + "..."
        if command.args.get("clear") and element is not None and element.value:
            old = element.value if len(element.value) <= 80 else element.value[:77] + "..."
            return f"Replace {old!r} with {shown!r} in {name}"
        return f"Type {shown!r} into {name}"
    verb = {"click": "Click", "double_click": "Double-click", "scroll": "Scroll"}.get(
        command.kind, command.kind
    )
    return f"{verb} {name}"


def _review_tool(command: Command, tainted: bool, task: str) -> Review:
    args = command.args
    read_first = "it has read a web page during this task, so it asks before doing anything"
    match command.kind:
        case "system_info":
            if str(args.get("topic", "")) not in SYSTEM_TOPICS:
                return _result(command, "deny", "R2", "there is no such report about the laptop")
            if tainted:
                return _result(command, "confirm", "R0", read_first)
            return _result(command, "allow", "R0", "a read-only report about this laptop")
        case "shell":
            line = str(args.get("command", ""))
            if STORED_SECRETS.search(line):
                return _result(
                    command, "deny", "R2", "this could read your saved API key or Updraft's own settings"
                )
            if not line.strip() or len(line) > MAX_COMMAND:
                return _result(command, "deny", "R2", f"a command must be 1 to {MAX_COMMAND} characters")
            if HIDING_CHARACTERS.search(line) or line.count("\n") >= MAX_COMMAND_LINES:
                return _result(
                    command, "deny", "R2", "the command contains characters that hide what it does"
                )
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            if READ_ONLY_COMMAND.fullmatch(line.strip()) and ".." not in line:
                return _result(command, "allow", "R0", "listing or reading inside the work folder")
            return _result(command, "confirm", "R2", "a terminal command that may change something")
        case "write_file" | "make_folder":
            path = str(args.get("path", ""))
            if STORED_SECRETS.search(path):
                return _result(
                    command, "deny", "R2", "Updraft's own settings are not something it may change"
                )
            if not path.strip() or len(str(args.get("content", ""))) > MAX_FILE:
                return _result(command, "deny", "R2", "there is no path, or the file is far too big")
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            if not plain_relative(path):
                return _result(command, "confirm", "R2", "this is outside the work folder")
            parts = re.split(r"[\\/]+", path.lower())
            plain = command.kind == "make_folder" or parts[-1].endswith(PLAIN_SUFFIXES)
            if not plain or any(p.startswith(".") for p in parts):
                return _result(command, "confirm", "R2", "this file could run by itself or change settings")
            return _result(command, "allow", "R1", "a new file or folder inside the work folder")
        case "open_app":
            app = str(args.get("app", "")).lower()
            path = str(args.get("path") or "")
            if not app.strip():
                return _result(command, "deny", "R2", "no app was named")
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            if app not in KNOWN_APPS:
                return _result(command, "confirm", "R2", f"{app!r} is not one of the usual apps")
            if path and not plain_relative(path):
                return _result(command, "confirm", "R2", "this opens something outside the work folder")
            # Handing a FILE to another program can run it. Only a folder, in an app that shows folders, is
            # opened unasked; the host checks on disk that it really is a folder.
            if path and (app not in {"vscode", "explorer"} or "." in re.split(r"[\\/]+", path)[-1]):
                return _result(command, "confirm", "R2", "opening a file in an app can run it")
            return _result(command, "allow", "R1", "opening an app")
        case _:
            url = str(args.get("url") or "")
            if not url and not str(args.get("query") or "").strip():
                return _result(command, "deny", "R2", "there is nothing to search for")
            if url and not re.match(r"https?://", url, re.IGNORECASE):
                return _result(command, "deny", "R2", "only http and https pages can be opened")
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            if url and url not in task.split():
                return _result(command, "confirm", "R2", "a web address you did not give can carry data out")
            query = str(args.get("query") or "")
            private = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://\S+|\d{6,}", query)
            if len(query) > 150 or (private and private.group(0).lower() not in task.lower()):
                return _result(command, "confirm", "R2", "this search could carry something private out")
            return _result(command, "allow", "R0", "reading the web")


def review(command: Command, snapshot: UiaSnapshot, task: str, *, tainted: bool = False) -> Review:
    kind = command.kind
    if kind == "done":
        return _result(command, "allow", "R0", "no action")
    if kind == "browse":
        return _review_tool(command, tainted, task)
    if kind in {"shell", "write_file", "make_folder", "open_app", "system_info"}:
        return _review_tool(command, tainted, task)

    if kind == "press":
        keys = str(command.args.get("keys", "")).lower().replace(" ", "")
        focused = next((e for e in snapshot.elements if e.focused), None)
        if keys == "ctrl+a" and (focused is None or focused.value != ""):
            return _result(command, "confirm", "R2", "selecting everything puts the existing text at risk")
        if keys in {"enter", "space"} and focused is not None and IRREVERSIBLE.search(focused.name):
            return _result(command, "confirm", "R2", f"{keys} would activate {focused.name!r}")
        if keys in {"enter", "space"} and (focused is None or focused.type not in {"Edit", "Document"}):
            return _result(command, "confirm", "R2", f"{keys} could press a button that was not identified")
        if keys == "enter" and focused is not None and focused.type == "Edit":
            return _result(command, "confirm", "R2", "enter in a text box can submit a form or dialog")
        if keys in SAFE_KEYS:
            return _result(command, "allow", "R1", "ordinary editing or navigation key")
        if keys in CONFIRM_KEYS:
            return _result(command, "confirm", "R2", f"{keys} can save or send")
        return _result(command, "deny", "R2", f"the key combination {keys!r} is not on the allowed list")

    element = _element(snapshot, command.target)
    if element is None:
        return _result(command, "deny", "R2", "the target is not in the current snapshot")
    if not element.enabled:
        return _result(command, "deny", "R2", f"{element.name!r} is disabled")

    if kind == "scroll":
        return _result(command, "allow", "R0", "scrolling")

    if kind in {"click", "double_click"}:
        if IRREVERSIBLE.search(element.name):
            return _result(command, "confirm", "R2", f"{element.name!r} may not be reversible")
        if not element.name.strip() and element.type in {"Button", "MenuItem", "Hyperlink"}:
            return _result(command, "confirm", "R2", "an unlabelled control: its effect is unknown")
        return _result(command, "allow", "R1", "ordinary click")

    if kind == "type":
        text = str(command.args.get("text", ""))
        if not text or len(text) > MAX_TEXT:
            return _result(command, "deny", "R2", "there is no text to type, or far too much")
        if element.type not in {"Edit", "Document", "ComboBox", "Spinner"}:
            return _result(command, "deny", "R2", f"{element.type} is not a text field")
        if command.args.get("clear") and element.value != "":
            return _result(command, "confirm", "R2", "this would replace the text that is already in the box")
        for label, pattern in RISKY_VALUES:
            for match in pattern.finditer(text):
                if match.group(0).lower() not in task.lower():
                    return _result(command, "confirm", "R2", f"this would type {label} that you did not give")
        return _result(command, "allow", "R1", "typing into a text field")

    return _result(command, "deny", "R2", f"unknown command kind {kind!r}")
