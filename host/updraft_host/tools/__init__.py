"""The tool executor: terminal commands, files, opening apps and the web (ADR 0008).

Everything here runs only after ``updraft_protocol.rules`` gave a verdict in the host and, for a ``confirm``
verdict, after the user pressed Confirm. ``check_running`` is called before anything starts and then
repeatedly while it runs; it raises ``DispatchRefused`` once the session is paused, and whatever was started
is killed (INV-2, INV-3).
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import IO

from updraft_protocol import Command
from updraft_protocol.rules import (
    DENIED_EXES,
    HIDING_CHARACTERS,
    KNOWN_APPS,
    RUNNABLE,
    TOOLS,
    is_web_address,
    taints,
)

from updraft_host.input.allowlist import NEVER
from updraft_host.input.executor import Precondition, Unfinished
from updraft_host.input.gate import DispatchRefused
from updraft_host.tools import browser, find, folders, system, undo
from updraft_host.tools.job import Job

KINDS = TOOLS
COMMAND_TIMEOUT_S = 90.0  # a command that ran without asking
APPROVED_TIMEOUT_S = 900.0  # one the user confirmed: downloads and builds take minutes
MAX_OUTPUT_BYTES = 50_000_000  # a command that prints more than this is stopped before it fills the disk
MAX_OUTPUT = 4000
MAX_LISTED = 60
SIZING_LIMIT_S = 5.0  # counting what is inside folders stops here
MAX_WRITTEN_BYTES = 5_000_000_000  # a command that ran without asking; large clones fit
APPROVED_MAX_WRITTEN_BYTES = 10_000_000_000  # by one the user confirmed
MIN_FREE_BYTES = 2_000_000_000  # below this much free space, a command that has written a lot is stopped
LOW_DISK_WRITTEN_BYTES = 100_000_000  # "a lot"; docker pull stays far under it (its service does the writing)
_SECRET_NAME = re.compile(
    r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|CONN(?:ECTION)?_?STR|DATABASE_URL|"
    r"(?:^|_)(?:PAT|COOKIE|DSN)(?:$|_)|(?<!SSH)_AUTH(?:$|_)",
    re.IGNORECASE,
)
_URL_LOGIN = re.compile(r"://[^/\s:@]+:[^/\s@]+@")  # user:password inside an address
_PACKAGER_NAME = re.compile(r"^(_PYI|_MEI|PYINSTALLER)|^(QT_PLUGIN_PATH|QML2_IMPORT_PATH)$", re.IGNORECASE)
_SECRET_VALUE = re.compile(
    r"nvapi-[\w-]{8,}|\bsk-[\w-]{16,}|\bgh[opusr]_\w{16,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}|"
    r"\bxox[bp]-[\w-]{10,}|\bAIza[\w-]{30,}|\bAKIA[A-Z0-9]{12,}"
)
# A file name that seems to carry a secret, not merely to be about one: "passwords.xlsx" is a name to show,
# "password hunter2.txt" is not.
_SECRET_IN_NAME = re.compile(
    r"(?<![a-z])(?:pin|otp|cvv)(?:[\s_-]*code)?[\s_=:#.-]*\d{3,}|"
    r"(?:pass(?:word|code|phrase)|passwd|pwd|(?<![a-z])(?:pin|otp|cvv))(?:code)?"
    r"(?:[\s_=:#-]+(?:is[\s_=:-]+)?)(?=\S*\d)\S+|(?<!\d)(?:\d[ -]?){15}\d(?!\d)|"
    r"pass(?:word|code|phrase)[\s_]*(?:[=:]|is[\s_])[\s_]*\S+",
    re.IGNORECASE,
)


def _shown(path: str) -> str:
    """``path`` as it may be sent to the model: a part that seems to carry a secret is left out (INV-9)."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        stem, suffix = os.path.splitext(part)
        if _SECRET_IN_NAME.search(stem) or redact(part) != part:
            parts[i] = f"<name hidden, it may hold a secret>{suffix}"
    return "/".join(parts)


# The apps _open hands a file or folder to. Any other is only started.
TAKES_A_PATH = frozenset({"explorer", "vscode", "notepad", "paint", "chrome"})


def redact(text: str) -> str:
    """Take anything that looks like an API key out of text that will be shown or sent to a model (INV-9)."""
    return _SECRET_VALUE.sub("<redacted>", text)


def clean_env(env: Mapping[str, str]) -> dict[str, str]:
    """The environment a command gets: ours, without keys, tokens and passwords (INV-9)."""
    return {
        name: value
        for name, value in env.items()
        if not _SECRET_NAME.search(name)
        and not _PACKAGER_NAME.search(name)
        and (name.upper().endswith("PROXY") or not _URL_LOGIN.search(value))  # a proxy needs its login
    }


def _swap_in(new: str, target: Path) -> None:
    """``os.replace`` that keeps the old file's attributes and permissions.
    https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-replacefilew"""
    if os.name != "nt":
        os.replace(new, target)
        return
    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = [ctypes.c_wchar_p] * 3 + [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    replace.restype = ctypes.c_int
    if not replace(str(target), new, None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _shorten(text: str) -> str:
    text = redact(text).strip()
    if len(text) <= MAX_OUTPUT:
        return text
    half = MAX_OUTPUT // 2
    return f"{text[:half]}\n... ({len(text) - MAX_OUTPUT} characters left out) ...\n{text[-half:]}"


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(  # noqa: S603 - fixed argv
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],  # noqa: S607
            capture_output=True,
            timeout=10,
            check=False,
        )
    with contextlib.suppress(OSError):
        process.kill()


def _app_command(app: str) -> list[str] | None:
    """argv for one of the usual apps, or None if it is not installed."""
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    fixed = {
        "notepad": system / "System32" / "notepad.exe",
        "calculator": system / "System32" / "calc.exe",
        "paint": system / "System32" / "mspaint.exe",
        "explorer": system / "explorer.exe",
    }
    if app in fixed:
        found = fixed[app] if fixed[app].exists() else shutil.which(fixed[app].name)
        return [str(found)] if found else None
    if app == "vscode":
        launcher = shutil.which("code")
        candidates = [
            Path(launcher).resolve().parents[1] / "Code.exe" if launcher else None,
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft VS Code" / "Code.exe",
        ]
        exe = next((c for c in candidates if c is not None and c.is_file()), None)
        return [str(exe)] if exe else None
    return None


def _start_menu_shortcut(name: str) -> Path | None:
    """The Start menu entry with exactly this name. A near match could be a different app than the one the
    user read on the review card."""
    name = {"edge": "microsoft edge"}.get(name, name)
    for var in ("ProgramData", "APPDATA"):
        # The whole menu: some installers (Docker Desktop) put their entry beside Programs, not in it.
        root = Path(os.environ.get(var, "")) / "Microsoft" / "Windows" / "Start Menu"
        if not root.is_dir():
            continue
        for link in root.rglob("*.lnk"):
            if link.stem.lower() == name:
                return link
    return None


def _store_app(name: str) -> str | None:
    """The id of the Store app with exactly this name. Store apps have no shortcut file, only an entry in
    Windows' own list; a packaged one has "!" in its id."""
    shell = shutil.which("powershell")
    if shell is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            [shell, "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    try:
        found = json.loads(done.stdout.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    for app in found if isinstance(found, list) else [found]:
        if str(app.get("Name", "")).lower() == name and "!" in str(app.get("AppID", "")):
            return str(app["AppID"])
    return None


# Packages behind Store apps that are never opened, whatever they are called in the user's language.
_DENIED_PACKAGES = re.compile(
    r"WindowsTerminal|WindowsSubsystemForLinux|SUSE|Fedora|Alpine|QuickAssist|Claude|Anthropic|immersivecontrolpanel|SecHealthUI|PowerShell|Bitwarden|1Password|KeePass|Dashlane|"
    r"LastPass|Enpass|NordPass|Keeper|Ubuntu|Debian|KaliLinux|openSUSE|PythonSoftware|Updraft",
    re.IGNORECASE,
)


def _shortcut_target(link: Path) -> str:
    """The program a Start menu shortcut starts, or "" if it names none (a Store app or installer entry).
    WScript.Shell is a COM object, and each thread that uses COM has to initialise it first."""
    import comtypes  # Windows-only, imported lazily so tests run anywhere
    from comtypes.client import CreateObject

    comtypes.CoInitialize()  # type: ignore[no-untyped-call]
    try:
        return str(CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(link)).TargetPath)
    finally:
        comtypes.CoUninitialize()  # type: ignore[no-untyped-call]


def _denied_target(target: str) -> bool:
    program = PureWindowsPath(target)
    ending = program.suffix.lower()
    if ending in {".msc", ".cpl"}:  # Windows' admin consoles and Control Panel pages
        return True
    if ending not in {"", ".exe"} and RUNNABLE.search(program.name):  # a script behind a friendly name
        return True
    if re.fullmatch(r"(py|pyw|python[\d.]*w?|git-cmd)\.exe", program.name.lower()):
        return True
    return program.name.lower() in NEVER or (ending == ".exe" and program.stem.lower() in DENIED_EXES)


LINK_OUT = "a link in the work folder leads outside it; use list_folder to see names"
MAX_LINK_CHECK = 20_000  # entries


@dataclass
class ToolRunner:
    workspace: Path
    check_running: Callable[[], None]
    home: Path | None = None  # tests point this at a throwaway folder
    timeout_s: float = COMMAND_TIMEOUT_S
    approved_timeout_s: float = APPROVED_TIMEOUT_S
    max_written: int = MAX_WRITTEN_BYTES
    approved_max_written: int = APPROVED_MAX_WRITTEN_BYTES
    min_free: int = MIN_FREE_BYTES
    low_disk_written: int = LOW_DISK_WRITTEN_BYTES
    free_bytes: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free
    progress: Callable[[str], None] = lambda _line: (
        None
    )  # told what a running command is doing, about once a second
    started: bool = field(default=False, init=False)  # True once anything may have had an effect (S4)

    def resolve(self, path: str) -> Path:
        path = folders.expand(path, self.places())
        full = self.workspace / os.path.expandvars(os.path.expanduser(path))
        # A network path is never inside our folders, and looking it up could hang on a server that is away.
        return full if str(full).startswith("\\\\") else full.resolve()

    def places(self) -> dict[str, Path]:
        return folders.real(self.home or Path.home())

    def located(self, line: str) -> str:
        """A command as it will run, with the user's own folders where they really are."""
        return folders.expand_line(line, self.places())

    def left_behind(self, line: str) -> list[str]:
        return folders.left_behind(line, self.places(), self.home or Path.home())

    def roots(self) -> list[Path]:
        """Where files may be created or replaced without asking: the work folder and the user's own folders,
        including the OneDrive copies of them."""
        home = (self.home or Path.home()).resolve()
        names = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")
        places = [home / name for name in names]
        places += [
            home / "OneDrive" / name for name in names
        ]  # not "OneDrive - <company>": that syncs to an employer
        places = [place for place in places if not folders.is_company(place)]
        places += [place for place in self.places().values() if folders.is_private(place, home)]
        return [self.workspace.resolve(), *places]

    def inside(self, path: Path) -> bool:
        return any(path.is_relative_to(root) for root in self.roots())

    def needs_review(self, command: Command) -> str:
        """What only the disk can tell the rules: a reason to ask the user first, or ""."""
        args = command.args
        if command.kind == "open_app" and is_web_address(str(args.get("path") or "")):
            return ""  # an address, already judged by the rules
        if command.kind == "shell":
            named: list[str] = []
            folders.expand_line(str(args.get("command", "")), self.places(), named.append)
            home = self.home or Path.home()
            real = [self.places()[name] for name in named]
            if not all(folders.is_private(place, home) and self.inside(place.resolve()) for place in real):
                return "that folder is shared or on a network, so others may see the change"
        if command.kind in ("write_file", "make_folder", "open_app", "list_folder") and args.get("path"):
            try:
                target = self.resolve(str(args["path"]))
            except (OSError, ValueError):
                return "this path could not be checked"
            if not self.inside(target):
                return "this is outside the work folder and your own folders"
            if command.kind == "write_file" and target.is_dir():
                return "this is a folder, not a file"
            if command.kind == "open_app" and not target.is_dir():
                return "this is not a folder, and opening a file in an app can run it"
        return ""

    def run(self, command: Command, *, approved: bool) -> str:
        """Perform ``command`` and return what the planner should see. Raises ``DispatchRefused`` if it may
        not run now and ``Precondition`` if it tried and failed (the planner can try something else)."""
        if command.kind not in KINDS:
            raise Precondition(f"{command.kind!r} is not a tool")
        if command.verdict not in ("allow", "confirm"):
            raise DispatchRefused("denied", "the safety gate did not allow this command")
        if not approved and (command.verdict == "confirm" or self.needs_review(command)):
            raise DispatchRefused("not_approved", "this command needs the user's approval first (INV-5)")
        self.check_running()
        self.started = True
        self.workspace.mkdir(parents=True, exist_ok=True)
        args = command.args
        try:
            match command.kind:
                case "system_info":
                    return _shorten(system.report(str(args.get("topic", "")), self.check_running))
                case "shell":
                    if not approved:
                        self._refuse_links(str(args["command"]))
                    # A command the user confirmed, or an everyday one such as a download, may take minutes.
                    return self._shell(
                        self.located(str(args["command"])),
                        long=approved or command.reversibility == "R1",
                        max_written=self.approved_max_written if approved else self.max_written,
                    )
                case "make_folder":
                    folder = self.resolve(str(args["path"]))
                    folder.mkdir(parents=True, exist_ok=True)
                    return f"folder ready: {folders.short(folder, self.places())}"
                case "write_file":
                    return self._write(str(args["path"]), str(args.get("content", "")), approved)
                case "open_app":
                    return self._open(str(args["app"]).lower(), str(args.get("path") or ""))
                case "list_folder":
                    return redact(
                        self._list(
                            str(args.get("path") or ""),
                            str(args.get("match") or ""),
                            args.get("sort") == "size",
                        )
                    )
                case "find_files":
                    return redact(
                        self._find(
                            str(args.get("name") or ""),
                            str(args.get("kind") or ""),
                            int(args.get("days") or 0),
                        )
                    )
                case "wait":
                    until = time.monotonic() + float(args["seconds"])
                    while time.monotonic() < until:
                        self.check_running()
                        time.sleep(0.1)
                    return ""
                case "compose_email":
                    fields = (str(args.get(k) or "") for k in ("to", "subject", "body"))
                    browser.open_own(browser.compose_address(str(args["service"]), *fields))
                    return "a draft is open in Chrome. It has not been sent"
                case _:
                    url = str(args.get("url") or "")
                    if url:
                        page = browser.browse(url, self.check_running)
                    else:
                        page = browser.search(str(args.get("query", "")), self.check_running)
                    return _shorten(page)
        except (OSError, browser.BrowserError) as exc:
            raise Precondition(redact(f"{type(exc).__name__}: {exc}")) from exc

    def _find(self, name: str, kind: str, days: int) -> str:
        """Desktop, Documents, Downloads and Pictures: where they really are, and their personal OneDrive
        copies. A folder that syncs to a company is left alone."""
        home = (self.home or Path.home()).resolve()
        names = ("Desktop", "Documents", "Downloads", "Pictures")
        places = self.places()
        real = [places[n] for n in names]
        looked = [place for place in real if folders.is_private(place, home)]
        looked += [home / n for n in names] + [home / "OneDrive" / n for n in names]
        looked = [place for place in looked if not folders.is_company(place)]
        found, total, complete = find.search(looked, name, kind, days, self.check_running)
        lines = [
            f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(f.modified))}  "
            f"{'folder' if f.folder else _size(f.size)}  {_shown(folders.short(f.path, places))}"
            for f in found
        ]
        if not lines:
            lines = ["nothing by that name in Desktop, Documents, Downloads or Pictures"]
        if total > len(found):
            lines.append(f"... and {total - len(found)} older ones")
        if not complete:
            lines.append("(not everything was searched: it took too long, or a folder could not be read)")
        if any(part.lower().startswith("onedrive - ") for place in real for part in place.parts):
            lines.append("(folders that sync to a company were not searched)")
        return "\n".join(lines)

    def _list(self, path: str, match: str, by_size: bool = False) -> str:
        """Newest first, so what was just downloaded is never cut off, or largest first, folders counted with
        what is in them. Names, sizes and dates only."""
        folder = self.resolve(path) if path else self.workspace
        rows = []
        until = time.monotonic() + SIZING_LIMIT_S
        with os.scandir(folder) as entries:
            for entry in entries:
                if match.lower() in entry.name.lower():
                    with contextlib.suppress(OSError):
                        info = entry.stat()
                        is_dir, size = entry.is_dir(), info.st_size
                        if by_size and is_dir:
                            own = entry.stat(follow_symlinks=False)
                            linked = getattr(own, "st_file_attributes", 0) & 0x400  # a junction or link
                            size = 0 if linked else self._folder_size(entry.path, until)
                        rows.append((info.st_mtime, entry.name, is_dir, size))
        rows.sort(key=lambda r: r[3] if by_size else r[0], reverse=True)

        def kind(is_dir: bool, size: int) -> str:
            if not is_dir:
                return _size(size)
            return f"{_size(size)} folder" if by_size else "folder"

        lines = [
            f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(when))}  {kind(is_dir, size)}  {_shown(name)}"
            for when, name, is_dir, size in rows[:MAX_LISTED]
        ]
        rest = "smaller" if by_size else "older"
        more = f"\n... and {len(rows) - MAX_LISTED} {rest} ones" if len(rows) > MAX_LISTED else ""
        if by_size and time.monotonic() > until:
            more += "\n(folder sizes are partial: counting them took too long)"
        return (
            "\n".join(lines) + more if lines else "nothing there matches" if match else "the folder is empty"
        )

    def _folder_size(self, path: str, until: float) -> int:
        """The bytes of the files under ``path``. Links and junctions are not followed."""
        total, stack = 0, [path]
        while stack and time.monotonic() < until:
            self.check_running()
            with contextlib.suppress(OSError), os.scandir(stack.pop()) as entries:
                for entry in entries:
                    self.check_running()
                    if time.monotonic() >= until:
                        break
                    with contextlib.suppress(OSError):
                        info = entry.stat(follow_symlinks=False)
                        if getattr(info, "st_file_attributes", 0) & 0x400:  # a reparse point leads elsewhere
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += info.st_size
        return total

    def _write(self, path: str, content: str, approved: bool) -> str:
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not approved and not self.inside(target.parent.resolve() / target.name):
            raise Precondition(
                "the path now points somewhere outside the folders I may write to"
            )  # a link changed
        saved = self._keep(target) if target.exists() else None
        data = content.encode("utf-8")
        # "r+b" so that a file that cannot be written fails before the copy is offered to "undo", and so
        # that a hidden file, which "wb" is refused for, can still be written.
        with target.open("r+b" if saved else "wb") as file:
            if saved:
                self._note(target, saved)
                file.truncate()
            file.write(data)
        note = f" (the old version is saved at {saved})" if saved else ""
        return f"wrote {len(content)} characters to {folders.short(target, self.places())}{note}"

    def undo_folder(self) -> Path:
        return Path(os.environ.get("UPDRAFT_UNDO") or (self.home or Path.home()) / ".updraft" / "undo")

    def last_change(self) -> undo.Change | None:
        return undo.latest(self.undo_folder())

    def why_not_restore(self, change: undo.Change) -> str:
        return undo.refusal(change, self.undo_folder(), self.roots())

    def restore(self, change: undo.Change) -> Path | None:
        """Put the saved copy back. Only for a change the user confirmed on the card (INV-5). The version
        there now is saved first, and its copy's path returned; None if the file was gone."""
        self.check_running()
        if problem := self.why_not_restore(change):
            raise Precondition(problem)
        data = change.copy.read_bytes()  # before anything that prunes old copies
        target = change.original
        target.parent.mkdir(parents=True, exist_ok=True)
        saved = self._keep(target) if target.exists() else None
        descriptor, name = tempfile.mkstemp(prefix=".updraft-undo-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
            self.check_running()  # Stop may have come in the meantime (INV-2)
            if saved and target.read_bytes() != saved.read_bytes():
                raise Precondition("the file changed just now, so I left it as it is")
            if saved:
                _swap_in(name, target)
            else:
                try:
                    os.rename(name, target)  # on Windows this fails if a file has appeared meanwhile
                except FileExistsError as exc:
                    raise Precondition("the file changed just now, so I left it as it is") from exc
            if saved:  # only now: a restore that failed must leave the same undo on offer
                with contextlib.suppress(OSError):  # the file is restored; the caller sees it is not offered
                    self._note(target, saved)
        finally:
            Path(name).unlink(missing_ok=True)
        return saved

    def _keep(self, target: Path) -> Path:
        """A copy of a file that is about to be replaced, so that replacing it can be undone. Copies older
        than 30 days are removed."""
        folder = self.undo_folder()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for number in range(1000):
            copy = folder / f"{stamp}-{number}-{target.name}"
            try:
                with copy.open("xb") as out, target.open("rb") as source:
                    shutil.copyfileobj(source, out)
                break
            except FileExistsError:
                continue
        else:
            raise Precondition("I could not save the old version first, so I did not replace the file")
        pruned = False
        for old in folder.glob("*-*-*"):
            with contextlib.suppress(OSError):
                if old.is_file() and time.time() - old.stat().st_mtime > 30 * 86400:
                    old.unlink()
                    pruned = True
        if pruned:
            with contextlib.suppress(OSError):  # tidying only: the index may stay long
                undo.compact(folder)
        return copy

    def _note(self, target: Path, copy: Path) -> None:
        """Offer this copy to the next "undo". Its name starts with the time it was saved."""
        record = {"time": copy.name[:15], "original": str(target), "copy": str(copy)}
        with (self.undo_folder() / "index.jsonl").open("a", encoding="utf-8") as index:
            index.write(json.dumps(record) + "\n")

    def _open(self, app: str, path: str) -> str:
        if app == "chrome":
            if path and not is_web_address(path):
                path = self.resolve(path).as_uri()
            browser.open_own(path)
            return "Chrome is open"
        if path and (app not in TAKES_A_PATH or is_web_address(path)):
            self.started = False  # said, not dropped: the app would open without it and look like a success
            raise Precondition(
                "I can only open a file or folder with explorer, vscode, notepad, paint or chrome"
            )
        target = str(self.resolve(path)) if path else ""
        if app in KNOWN_APPS:
            argv = _app_command(app)
            if argv is None:
                raise Precondition(f"{app} does not seem to be installed")
            if app == "explorer" and not target:
                target = str(self.workspace)
            subprocess.Popen(  # noqa: S603 - argv list, no shell
                [*argv, target] if target else argv, env=clean_env(os.environ), cwd=self.workspace
            )
            return f"opened {app}" + (f" with {target}" if target else "")
        link = _start_menu_shortcut(app)
        if link is None:
            app_id = _store_app(app)
            if app_id is None:
                self.started = False
                raise Precondition(
                    f"I could not find an app called {app!r} in the Start menu. Try its full name there"
                )
            if _DENIED_PACKAGES.search(app_id) or not re.fullmatch(r"[\w.-]+![\w.-]+", app_id, re.ASCII):
                self.started = False
                raise DispatchRefused("denied", f"{app!r} is a program I never open")
            self.check_running()  # the lookup takes a moment, and Stop may have come (INV-2)
            explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
            subprocess.Popen([str(explorer), f"shell:AppsFolder\\{app_id}"])  # noqa: S603 - checked id
            return f"opened {app}"
        try:
            program = _shortcut_target(link)
        except Exception as exc:  # COM errors are not OSError; unchecked means not opened
            raise Precondition(f"I could not check what the shortcut {link.stem!r} starts") from exc
        if _denied_target(program):
            self.started = False  # nothing ran, so this step is not "unknown" afterwards
            raise DispatchRefused("denied", f"{link.stem!r} starts a program I never open")
        self.check_running()
        os.startfile(link)  # noqa: S606 - the user confirmed this app by name
        return f"opened {link.stem}"

    def _check_disk(self, job: Job, max_written: int) -> None:
        """Stop a command that is filling the disk, for example one that reads its own output file."""
        written = job.written()
        reason = ""
        if written > max_written:
            reason = f"it had written more than {_size(max_written)} to your disk"
        elif written > self.low_disk_written:
            free = []
            for place in (self.workspace, self.home or Path.home(), Path(tempfile.gettempdir())):
                with contextlib.suppress(OSError):
                    free.append(self.free_bytes(place))
            if free and min(free) < self.min_free:
                reason = f"your disk has less than {_size(self.min_free)} free and it was still writing"
        if reason:
            message = f"I stopped the command because {reason}. What it wrote is still there."
            self.progress(message)  # on screen for the user, not only in the planner's error
            raise Unfinished(message)

    def _refuse_links(self, line: str) -> None:
        """A listing of the work folder does not count as outside text, so it must not show the names behind
        a link that leads out of it. Text alone cannot show this; the disk can."""
        words = line.split()
        if (
            not words
            or words[0].lower() not in {"get-childitem", "dir", "ls"}
            or taints("shell", {"command": line})
        ):
            return
        root = self.workspace.resolve()
        flags = [w[1:].lower() for w in words[1:] if w.startswith("-")]
        deep = any(f == "s" or (f and ("recurse".startswith(f) or "depth".startswith(f))) for f in flags)
        pending = [root] if deep else []
        for word in words[1:]:
            if not word.startswith("-") and not (self.workspace / word).resolve().is_relative_to(root):
                raise Precondition(LINK_OUT)
        looked = 0
        while pending:
            try:
                with os.scandir(pending.pop()) as found:
                    entries = list(found)
                for entry in entries:
                    looked += 1
                    self.check_running()
                    if looked > MAX_LINK_CHECK:
                        raise Precondition("too much to check for links: list one folder, or use list_folder")
                    if getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400:
                        if not Path(entry.path).resolve().is_relative_to(root):
                            raise Precondition(LINK_OUT)
                    elif entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
            except OSError as exc:
                raise Precondition("I could not check for links there: use list_folder") from exc

    def _shell(self, line: str, *, long: bool, max_written: int) -> str:
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if shell is None:
            raise Precondition("PowerShell is not available")
        limit = self.approved_timeout_s if long else self.timeout_s
        # Opened twice: the command writes through one handle and we read its progress through the other.
        descriptor, name = tempfile.mkstemp(prefix="updraft-", suffix=".out")
        job: Job | None = None
        try:
            with os.fdopen(descriptor, "wb") as out, open(name, "rb") as tail:
                process = subprocess.Popen(  # noqa: S603 - running the approved command is the feature
                    [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", line],
                    cwd=self.workspace,
                    env={**clean_env(os.environ), "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"},
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                job = Job.around(process)  # so that a stop also reaches programs the command started
                started = time.monotonic()
                report_at = started + 2
                try:
                    while process.poll() is None:
                        self.check_running()
                        self._check_disk(job, max_written)
                        now = time.monotonic()
                        if now - started > limit:
                            raise Unfinished(f"the command was still running after {limit:.0f} s")
                        if now >= report_at:
                            report_at = now + 1
                            size = os.fstat(tail.fileno()).st_size
                            if size > MAX_OUTPUT_BYTES:
                                raise Unfinished("the command printed too much and was stopped")
                            self.progress(_progress_line(tail, size, now - started))
                        time.sleep(0.05)
                except BaseException:
                    job.kill()
                    _kill_tree(process)
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        process.wait(5)
                    raise
                size = os.fstat(tail.fileno()).st_size
                keep = 200_000
                tail.seek(0)
                data = tail.read(keep)
                if size > keep:
                    tail.seek(max(keep, size - keep))
                    data += b"\n...\n" + tail.read(keep)
                text = _shorten(data.decode("utf-8", errors="replace"))
        finally:
            _discard(name, job)
        if process.returncode != 0:
            raise Precondition(f"the command failed (exit code {process.returncode}):\n{text}")
        return text or "(the command finished and printed nothing)"


def _size(count: int) -> str:
    return f"{count / 1e9:g} GB" if count >= 1e9 else f"{count / 1e6:g} MB"


def _discard(name: str, job: Job | None) -> None:
    """Delete a command's output file. If that fails, something the command left running still writes to it,
    with nobody watching how much: stop it. A program it opened that does not use our output is left alone."""
    try:
        os.remove(name)
    except OSError:
        if job is not None:
            job.kill()
        for _ in range(20):
            time.sleep(0.05)
            with contextlib.suppress(OSError):
                os.remove(name)
                break
    finally:
        if job is not None:
            job.close()


def _progress_line(tail: IO[bytes], size: int, seconds: float) -> str:
    window = 4096
    tail.seek(max(0, size - window))
    text = tail.read(window).decode("utf-8", errors="replace").replace("\r", "\n")
    if size > window:  # the first line is cut off, and half a key would no longer look like a key
        text = text.partition("\n")[2]
    lines = HIDING_CHARACTERS.sub("", redact(text)).split("\n")
    last = next((" ".join(line.split()) for line in reversed(lines) if line.strip()), "")
    minutes, rest = divmod(int(seconds), 60)
    clock = f"{minutes}m {rest:02d}s" if minutes else f"{rest}s"
    return f"Running for {clock}" + (f": {last[:160]}" if last else "...")
