"""Rule-based safety gate (INV-4, INV-5, INV-7). Rules only; there is no model score that could override them.

Both processes run it: the engine before it proposes a command, and the host again before it acts.
``review`` takes the planner's proposed command plus the snapshot it was planned from and returns the command
with ``verdict`` and ``reversibility`` filled in by the rules. Whatever verdict the model claimed is ignored.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from updraft_protocol.messages import Command, Element, UiaSnapshot, Verdict

# INV-5: words on a control that mean the action cannot be taken back.
IRREVERSIBLE = re.compile(
    r"\b(send|delete|remove|erase|discard|trash|buy|purchase|order|pay|checkout|publish|post|share|transfer|"
    r"submit|install|uninstall|reset|format|overwrite|replace all|sign|confirm|apply|ok|yes|don'?t save|"
    r"approve|accept|allow|merge|subscribe|unsubscribe|withdraw|revoke|deactivate|deploy|donate|"
    r"authori[sz]e|grant|place bid|book now)\b",
    re.IGNORECASE,
)
_COOKIE_CONSENT = re.compile(
    r"\b(accept|allow)(?:\s+(?:all|only|the|necessary|essential|optional))*\s+cookies?\b", re.IGNORECASE
)
# Opening one of these runs it, so a click that opens it asks. Explorer can hide the ending: a known limit.
RUNNABLE = re.compile(
    r"\.(exe|bat|cmd|ps1|psm1|vbs|vbe|js|jse|wsf|wsh|msi|msp|msix|appx|lnk|url|scr|reg|hta|jar|pyw|py|cpl|pif|"
    r"msc|inf|chm)$",
    re.IGNORECASE,
)
# The endings that are run by a single click too (a download bar), without catching a link like "Node.js".
RUNS_ON_ONE_CLICK = re.compile(r"\.(exe|msi|bat|cmd|ps1|vbs|scr|reg|hta)(?!\w|\.\w)", re.IGNORECASE)
# INV-5: controls that run code. Only a click on one asks; the words are matched at the start of the name.
RUNS_CODE = re.compile(
    r"\s*(?:run\s+(?:python|script|(?:build\s+)?task|selection|selected|file|code|cell|all|without debugging|"
    r"current|active|tests?|project|program|macro|command|as|anyway)|(?:start|restart)\s+debugging|"
    r"debug\s+(?:python|file|test|cell)|execute|launch\s+(?:program|application|app|file|configuration))\b",
    re.IGNORECASE,
)
# The bare word, with an optional shortcut after it. Only on a button: a "Run" menu just opens.
RUN_BUTTON = re.compile(
    r"\s*(?:run|launch)(?:\s*\([^)]*\)|\s+(?:(?:ctrl|shift|alt)\+\S+|f\d{1,2}))*\s*", re.IGNORECASE
)
# Explorer's address and search boxes start programs: a command line typed there runs when "Go" is clicked.
_ADDRESS_BOX = re.compile(r"\s*address(?:\s*$|\s+bar\b|:)", re.IGNORECASE)
_SEARCH_BOX = re.compile(r"\s*search\b", re.IGNORECASE)
_GO_BUTTON = re.compile(r"\s*go\s*", re.IGNORECASE)
_GO_TO = re.compile(r"""\s*go to ["'\u201c]""", re.IGNORECASE)
_PLACES = frozenset(
    {"desktop", "documents", "downloads", "pictures", "music", "videos", "home", "this pc", "quick access",
     "gallery", "recycle bin", "onedrive", "libraries", "network"}
)  # fmt: skip
_FOLDER_START = re.compile(
    r"(?:[a-z]:|~|%USERPROFILE%|\\\\[\w.$-]+|Desktop|Documents|Downloads|Pictures|Music|Videos)(?=[\\/]|$)",
    re.IGNORECASE,
)
# Anywhere in a path, also before arguments: an ending that runs.
_RUNS_IN_PATH = re.compile(RUNNABLE.pattern.replace("|chm)$", r"|chm|com)(?![\w.])"), re.IGNORECASE)
_OPTION = re.compile(r"(?:^|\s)[-/]\S")
DELETE_IS_TEXT = frozenset(
    {"notepad.exe", "winword.exe", "code.exe"}
)  # Delete in their page only removes text
# A web address typed without "http://": in an address bar it can carry data out all the same.
SCHEMELESS_ADDRESS = re.compile(
    r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|net|org|io|co|in|me|app|dev|ai|xyz|info|biz|us|eu|fr|jp|br|ca|au|nl|"
    r"se|ch|cc|pw|icu|cloud|link|live|page|tech|store|ru|cn|uk|de|ly|sh|so|to|gg|tk|top|site|online)"
    r"(?::\d+)?[/?#]\S+"
    r"|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?[/?#]\S*"
    r"|(?<![:\w/])//[\w-]+(?:\.[\w-]+)+\S*"
    r"|\bjavascript:\S+|\b(?:file|ftp):/\S*|\bdata:[a-z]+/\S+",
    re.IGNORECASE,
)
# Where a clone or a pull may come from without asking. Anywhere else can be used to carry data out.
_FAMILIAR_CLONE = re.compile(
    r"git[ ]+clone[ ]+https://(?:github\.com|gitlab\.com|bitbucket\.org)/\S+(?:[ ]+\S+)?", re.IGNORECASE
)
_FAMILIAR_REGISTRIES = frozenset(
    {"docker.io", "ghcr.io", "mcr.microsoft.com", "nvcr.io", "quay.io", "registry.k8s.io"}
)
SAFE_KEYS = frozenset(
    {
        "enter", "tab", "shift+tab", "backspace", "delete", "space", "up", "down", "left", "right",
        "home", "end", "pageup", "pagedown", "ctrl+a", "ctrl+z", "ctrl+y", "ctrl+end", "ctrl+home",
        "escape", "ctrl+tab", "ctrl+shift+tab", "volumeup", "volumedown", "volumemute",
        "medianext", "mediaprev", "mediaplaypause",
    }
)  # fmt: skip
BROWSERS = frozenset(
    {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe",
     "chromium.exe", "librewolf.exe", "zen.exe", "iexplore.exe"}
)  # fmt: skip
# New tab, address bar, find in page, print. In another app the same keys can do anything, so only here.
BROWSER_KEYS = frozenset({"ctrl+t", "ctrl+l", "ctrl+f", "ctrl+p"})
# Home pages whose address does not follow from the name the user says.
SITES = {
    "gmail": "mail.google.com", "google calendar": "calendar.google.com", "google drive": "drive.google.com",
    "google docs": "docs.google.com", "google sheets": "sheets.google.com", "google maps": "maps.google.com",
    "my calendar": "calendar.google.com",
    "outlook": "outlook.live.com", "whatsapp": "web.whatsapp.com", "chatgpt": "chatgpt.com",
}  # fmt: skip
# An address in the user's words, whole: "o'brien@x.com" must not count as brien@x.com.
_GIVEN_EMAIL = re.compile(
    r"""(?<![^\s<(,;:"])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?!\w)""", re.IGNORECASE
)
# Menu items that run, paste or end something. "Open" does so only in Explorer's menus; elsewhere it is a
# dialog.
MENU_RISK = re.compile(
    r"\s*(?:run\s+\w|paste|empty|restart|shut ?down|sleep|sign out|log ?out|clear|end task|eject|disconnect)",
    re.IGNORECASE,
)
_MENU_OPEN = re.compile(r"\s*(?:open|edit|print|extract|mount)\b", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", re.ASCII)
MAIL_SERVICES = frozenset({"gmail", "outlook"})
MAX_EMAIL = 3000  # subject and body together: they travel in the address of the compose page
MAX_WAIT_S = 10
MAX_ROW_LABEL = 40
CONFIRM_KEYS = frozenset({"ctrl+s", "ctrl+enter", "ctrl+n", "ctrl+c"})
# INV-7: typed values that could become a URL, path, address, script or amount.
RISKY_VALUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a web address", re.compile(r"(https?://|\bwww\.)\S+", re.IGNORECASE)),
    ("a web address", SCHEMELESS_ADDRESS),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("a file path", re.compile(r"([a-zA-Z]:\\|\\\\|%\w+%|\.\.[\\/])\S*")),
    (
        "an amount of money",
        re.compile(r"([$€£₹]\s?\d(?:[\d,.]*\d)?|\b\d+(\.\d+)?\s?(usd|inr|eur|rs)\b)", re.IGNORECASE),
    ),
    (
        "a command or script",
        re.compile(r"\b(powershell|cmd(\.exe)?|curl|invoke-|rm |del |reg add)", re.IGNORECASE),
    ),
)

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
# Written or renamed to without asking. Not .py: Python runs some by name alone (conftest, sitecustomize).
PLAIN_SUFFIXES = (".txt", ".md", ".csv", ".json", ".toml", ".yaml", ".yml", ".log")
MAX_COMMAND_LINES = 12
# Characters that make a command look different from what it is: controls, bidi overrides, zero-width marks,
# Unicode line separators, and a bare carriage return.
HIDING_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
SYSTEM_TOPICS = frozenset({"performance", "storage", "network"})
# What a moved or created file may be called when it is not plain text: documents and media, never code.
DOCUMENT_SUFFIXES = (
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".odt", ".ods", ".rtf",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".mp3", ".wav", ".mp4", ".mov", ".mkv", ".zip",
)  # fmt: skip
# What ``find_files`` may be asked to look for: kind -> the endings that count. A folder has none.
FILE_KINDS: dict[str, tuple[str, ...]] = {
    "document": (".pdf", ".docx", ".doc", ".odt", ".rtf", ".txt", ".md"),
    "pdf": (".pdf",),
    "spreadsheet": (".xlsx", ".xls", ".ods", ".csv"),
    "presentation": (".pptx", ".ppt", ".odp"),
    "image": (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".svg"),
    "video": (".mp4", ".mov", ".mkv", ".avi", ".webm"),
    "audio": (".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"),
    "archive": (".zip", ".7z", ".rar", ".tar", ".gz"),
    "folder": (),
}
MAX_FIND_DAYS = 3650
# The user's typed words ask for a file, so looking for one needs no card.
_ASKS_FOR_A_FILE = re.compile(
    r"\b(find|search|look\w*|locate|where|open|show|list|which|latest|newest|recent\w*|attach|files?|folders?|"
    r"documents?|pdfs?|spreadsheets?|presentations?|photos?|pictures?|images?|videos?|downloads?)\b",
    re.IGNORECASE,
)
PLAIN_EDITORS = frozenset({"notepad.exe"})  # Enter and line breaks there are only text
TERMINAL_LIKE = re.compile(
    r"terminal|xterm|command prompt|powershell|\bconsole\b|\bbash\b|\bshell\b", re.IGNORECASE
)
# ADR 0012: the user's own folders may be written to without asking. Anything else outside the work folder
# asks.
USER_FOLDER = re.compile(
    r"(?:~|%USERPROFILE%|\$env:USERPROFILE|[A-Za-z]:\\Users\\[^\\/:]+)[\\/]"
    r"(?:Desktop|Documents|Downloads|Pictures|Music|Videos)(?:[\\/][^\\/:*?\"<>|]+)*[\\/]?",
    re.IGNORECASE,
)
_REF = r"[a-z0-9][a-z0-9._/-]{0,100}(?::[A-Za-z0-9._-]{1,128})?"  # a container image name
_QUOTED = (  # the same in quotes, where a name may hold spaces. Nothing in it can expand or be a wildcard
    r"(?:~[\\/](?:Desktop|Documents|Downloads|Pictures|Music|Videos)"
    r"(?:[\\/][A-Za-z0-9_][A-Za-z0-9_.,()&+ -]*)*"
    r"|[A-Za-z0-9_][A-Za-z0-9_.,()&+ \\/-]*)"
)
_ARG = (
    rf"(?:'{_QUOTED}'|\"{_QUOTED}\""
    r"|~[\\/](?:Desktop|Documents|Downloads|Pictures|Music|Videos)(?:[\\/][A-Za-z0-9_.-]+)*"
    r"|[A-Za-z0-9_][A-Za-z0-9_.\\/-]*)"
)  # a plain path: no options, no spaces, no drive letters
# Everyday commands that run without a card. One command, literal spaces, no pipes, quotes or variables.
# Anything that removes or overwrites is not in here, so it asks.
DOCKER_QUIET = re.compile(
    rf"docker[ ]+(?:pull[ ]+{_REF}|images|ps(?:[ ]+-a)?|version|info|image[ ]+ls)", re.IGNORECASE
)
_NAMED = r"(?:[ ]+-(?:Path|LiteralPath|Name))?"
_KIND = r"(?:[ ]+-ItemType[ ]+(?:File|Directory))?"
KNOWN_SAFE_COMMAND = re.compile(
    rf"{DOCKER_QUIET.pattern}"
    r"|docker[ ]+(?:volume|network)[ ]+ls|docker[ ]+system[ ]+df"
    r"|git[ ]+(?:status|log(?:[ ]+--oneline)?|diff|branch|fetch|pull|remote[ ]+-v"
    rf"|clone[ ]+https://[A-Za-z0-9._~:/@%+-]+(?:[ ]+{_ARG})?)"
    rf"|New-Item{_KIND}{_NAMED}[ ]+{_ARG}{_KIND}(?:[ ]+-Name[ ]+{_ARG})?"
    rf"|(?:Move-Item|Rename-Item)(?:[ ]+-(?:Path|LiteralPath))?[ ]+{_ARG}"
    rf"(?:[ ]+-(?:Destination|NewName))?[ ]+{_ARG}"
    rf"|(?:mkdir|md)[ ]+{_ARG}"
    r"|(?-i:rundll32\.exe user32\.dll,LockWorkStation)"  # locks the screen; only written exactly so
    r"|Get-(?:Process|Service|ChildItem|Content|Item|Location|Date|Volume|PSDrive|ComputerInfo|Disk"
    r"|NetAdapter|NetIPAddress|Command|Help|Host|Uptime)"
    rf"(?:[ ]+(?:-?[A-Za-z0-9_.-][A-Za-z0-9_.\\/-]*|{_ARG}))*",
    re.IGNORECASE | re.ASCII,
)
# INV-9: ways a command can read the saved API key or Updraft's own settings. Refused outright, so there is no
# card to approve by mistake. Second line of defence: the key is also kept out of every command's environment.
STORED_SECRETS = re.compile(
    r"\b(cmdkey|vaultcmd|CredRead\w*|CredEnumerate\w*|Get-StoredCredential|PasswordVault|keyring|win32cred)\b"
    r"|NVIDIA_API_KEY|Microsoft\.CredentialManager"
    # Windows' own screens for stored passwords: keymgr (also through rundll32), the backup wizard and the
    # Control Panel id of Credential Manager
    r"|\bkeymgr\.(?:dll|cpl)\b|\brundll32\b[^|;\n]*\bkeymgr\b|\bKRShowKeyMgr\b|\bcredwiz\b"
    r"|1206F5F1-0569-412C-8FEC-3204630DFB70"
    r"|\bupdraf~\d"  # the folder's 8.3 short name
    r"|\.upd\w*[*?]|\.\[u\]|[\\/]\*\w*draft[\\/]"  # wildcards that would match the folder
    r"|(?:^|[\\/'\"\s~=(,;])\.u\w*[*?\[]"
    r"|updraft-(?:memory|history|routines)"  # the files it keeps for the user, whichever way they are reached
    r"|(?:^|[\\/'\"\s~=(,;])\.updraft(?=$|[\\/'\"\s),;*])",
    re.IGNORECASE,
)
# Updraft's own folder and the facts, history and routines in it, as a window or control shows them. No step
# may act there, or a page could steer the agent into writing what it will later be told to remember (INV-7).
MEMORY_PLACE = re.compile(
    r"updraft-(?:memory|history|routines)|\bupdraf~\d|(?:^|[\\/'\"\s~=(,;])\.updraft(?=$|[\\/'\"\s),;*])",
    re.IGNORECASE,
)
KNOWN_APPS = frozenset({"vscode", "chrome", "notepad", "calculator", "paint", "explorer"})
# Apps that are never opened: by exe name, and by the name the Start menu shows.
DENIED_EXES = frozenset(
    {"control", "regedit", "mmc", "taskmgr", "systemsettings", "cmd", "powershell", "pwsh", "credwiz",
     "powershell_ise", "wt", "wsl", "keepassxc"}
)  # fmt: skip
DENIED_NAMES = frozenset(
    {"windows powershell", "windows powershell ise", "command prompt", "terminal", "registry editor",
     "task manager", "control panel", "settings", "windows terminal", "run"}
)  # fmt: skip
_ORDER: dict[Verdict, int] = {"allow": 0, "confirm": 1, "deny": 2}


# Kinds the host's tool runner performs. They act on no control of a window.
TOOLS = frozenset(
    {
        "shell",
        "write_file",
        "make_folder",
        "open_app",
        "browse",
        "system_info",
        "compose_email",
        "wait",
        "list_folder",
        "find_files",
    }
)


# Apps that show what other people wrote: pages, mail, chat.
PAGE_APPS = BROWSERS | {
    "outlook.exe", "olk.exe", "thunderbird.exe", "slack.exe", "teams.exe", "ms-teams.exe", "discord.exe",
    "telegram.exe", "whatsapp.exe", "whatsapp.root.exe", "signal.exe", "zoom.exe", "hxoutlook.exe",
    "mailclient.exe", "notion.exe", "linkedin.exe", "messenger.exe", "skype.exe", "viber.exe", "line.exe",
}  # fmt: skip


def works_in_an_app(command: Command) -> bool:
    """This step acts in a window or brings one up, so what is in front next is there because of the task."""
    return command.kind not in TOOLS or command.kind in {"open_app", "compose_email"}


def asks_after_a_page(command: Command, task: str) -> bool:
    """After the agent has worked in one of ``PAGE_APPS``, a tool step may have been put in its head by the
    page (INV-7). Opening a usual app, or a site the user named, cannot do what a page would want."""
    if command.kind not in TOOLS or command.kind == "wait":
        return False
    path = str(command.args.get("path") or "")
    if command.kind == "open_app" and str(command.args.get("app", "")).lower() in KNOWN_APPS:
        return bool(path) and not (is_web_address(path) and site_named_by_user(path, task))
    return True


# A folder whose name ends ".{id}" is shown by Explorer as that Windows page (All Tasks, Control Panel),
# although its path looks like an ordinary one.
PAGE_FOLDER = re.compile(r"\.\{[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\}", re.IGNORECASE)


def denied_app(app: str) -> bool:
    name = re.sub(r"\.exe$|\s*\((?:x86|x64)\)$", "", app.strip().lower())
    return name in DENIED_EXES or name in DENIED_NAMES


def stricter(a: Verdict, b: Verdict) -> Verdict:
    return a if _ORDER[a] >= _ORDER[b] else b


_WATCHED_FOLDERS = frozenset({"windowspowershell", "powershell", "startup", "start menu", "appdata"})


# Parameters that send a Get- command to another machine, or ask for a login. PowerShell takes any prefix.
_REACHING = ("computername", "cimsession", "credential", "online", "session", "pssession")


def _reaches_out(line: str) -> bool:
    words = line.split()
    verb = words[0].lower()
    if not (verb.startswith("get-") or verb in {"dir", "ls", "cat", "type", "test-path", "pwd"}):
        return False
    for word in words[1:]:
        name = word[1:].lower() if word.startswith("-") else ""
        if not name or (name == "s" and verb in {"get-childitem", "dir", "ls"}):  # -s is -Recurse there
            continue
        if name == "cn" or any(
            full.startswith(name) for full in _REACHING if full != "pssession" or len(name) > 2
        ):
            return True
    return False


def _plain_folder(text: str) -> bool:
    """A folder path or the name of a usual place: nothing that could start a program."""
    if text.lower() in _PLACES:
        return True
    start = _FOLDER_START.match(text)
    if start is None:
        return False
    rest = text[start.end() :]
    if re.search(r'[:*?"<>|]', rest) or _RUNS_IN_PATH.search(rest) or re.search(r"\s[-/]\S", rest):
        return False
    parts = [x.lower() for x in re.split(r"[\\/]+", rest) if x]
    if any(x in {"system32", "syswow64", "windowsapps"} for x in parts[:-1]):
        return False  # a program there runs without its ending
    return not (len(parts) > 1 and parts[0] == "windows")


def _runs_something(box: str, text: str) -> bool:
    """True for text in Explorer's address or search box that is not a folder path or search words."""
    text = text.strip()
    if _SEARCH_BOX.match(box):
        words = not (re.search(r'[:\\/"<>|;=$^`%]', text) or _OPTION.search(text))
        return not (words or _plain_folder(text))
    return bool(_ADDRESS_BOX.match(box)) and not _plain_folder(text)


def _runs_code(element: Element, process: str) -> bool:
    """A click on this control runs code. Files and folders in a list or tree are judged by their ending."""
    if element.type in {"Edit", "Document", "TreeItem", "TabItem"}:
        return False
    if element.type == "ListItem" and process == "explorer.exe":
        return False
    if element.type in {"Button", "SplitButton", "Hyperlink"} and RUN_BUTTON.fullmatch(element.name):
        return True
    return RUNS_CODE.match(element.name) is not None


def _go_button(element: Element) -> bool:
    if _GO_TO.match(element.name):
        return True
    button = element.type in {"Button", "SplitButton", "MenuItem", "Hyperlink"}
    return button and _GO_BUTTON.fullmatch(element.name) is not None


def _safe_paths(line: str) -> bool:
    """For a command that creates or moves files: every path it names is something plain. A moved or renamed
    file must not become a script, a module, a profile or a startup item, so both ends are checked."""
    words = [w.strip("'\"") for w in re.findall(r"'[^']*'|\"[^\"]*\"|\S+", line)]
    if words[0].lower() == "git":  # git clone <url> [folder]: only the folder is a path
        words = ["clone", *words[3:]] if len(words) > 3 else ["clone"]
    if words[0].lower() in {"move-item", "rename-item"}:  # the first plain word is what gets moved
        source = next((w for w in words[1:] if not w.startswith("-")), "")
        where = [x for x in re.split(r"[\\/]+", source) if x]
        if len(where) == 2 and where[0] == "~":
            return False  # a whole user folder
    for word in words[1:]:
        if word.startswith("-") or word.lower() in {"file", "directory"}:
            continue
        parts = [x for x in re.split(r"[\\/]+", word) if x not in {"", "~"}]
        if any(x != x.strip().rstrip(".") for x in parts):
            return False  # Windows drops such a space or dot, so the name would not be the one judged
        if any(x.startswith(".") or x.lower() in _WATCHED_FOLDERS for x in parts):
            return False
        last = parts[-1] if parts else ""
        if "." in last and (
            last.endswith(".") or not last.lower().endswith((*PLAIN_SUFFIXES, *DOCUMENT_SUFFIXES))
        ):
            return False
    return True


def user_folder_path(path: str) -> bool:
    """True for a path inside the user's Desktop, Documents, Downloads, Pictures, Music or Videos folder as
    written. The host also resolves it on disk (links and junctions), so this is only the first filter."""
    text = path.strip()
    if ".." in text or not USER_FOLDER.fullmatch(text):
        return False
    owner = re.match(r"[A-Za-z]:[\\/]Users[\\/]([^\\/]+)", text)
    if owner and owner.group(1).lower() != (os.environ.get("USERNAME") or Path.home().name).lower():
        return False  # another account's folder
    if any(x.lower() in _WATCHED_FOLDERS for x in re.split(r"[\\/]+", text)):
        return False  # PowerShell modules and profiles run by themselves
    return all(
        not part.endswith((" ", ".")) for part in re.split(r"[\\/]+", text)[2:] if part not in {"", "."}
    )


# A listing of the work folder: names, sizes and dates, no file contents. A link already inside it can lead
# the listing outside, which text alone cannot show; -FollowSymlink still taints. The owner decided
# (2026-12-22) that names alone do not count as outside text. No colon, so never Env: or another drive.
_LISTING = re.compile(
    r"(?:Get-ChildItem|dir|ls)(?:[ ]+(?!-fol)[A-Za-z0-9_.-][A-Za-z0-9_.\\/-]*)*",
    re.IGNORECASE | re.ASCII,  # ASCII: no lookalike letters
)


def taints(kind: str, args: dict[str, object]) -> bool:
    """True if the result of this command is text from outside that the planner will read (INV-7). A plain
    listing of the work folder and the few docker commands that print only names and progress do not count."""
    if kind == "list_folder":  # the work folder's names, like a plain `dir` of it
        return str(args.get("path") or "") not in {"", ".", "./", ".\\"}
    if kind in {"browse", "system_info", "find_files"}:  # file names can be anyone's words
        return True
    if kind == "shell":
        line = str(args.get("command", "")).strip()
        if _LISTING.fullmatch(line) and ".." not in line:
            return False
        if line.lower() == "get-date":
            return False
        if not DOCKER_QUIET.fullmatch(line):
            return True
        # An image from another registry can print what its owner likes: only Docker Hub names stay quiet.
        host = re.match(r"docker[ ]+pull[ ]+([^/ ]+)/", line, re.IGNORECASE)
        return bool(host and re.search(r"[.:]", host.group(1)))
    return False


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


def _given(value: str, task: str) -> bool:
    """The user's own words contain this value whole: "$9" is not in "$95", nor "$9000"."""
    return re.search(rf"(?<!\w){re.escape(value)}(?!\w|[.,]\d)", task, re.IGNORECASE) is not None


def _named(name: str, task: str) -> bool:
    """The user's own words contain this name as a whole word."""
    return bool(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", task, re.IGNORECASE) is not None


def is_web_address(path: str) -> bool:
    return re.match(r"https?://", path, re.IGNORECASE) is not None


def site_named_by_user(url: str, task: str) -> bool:
    """The address the user typed, or only the home page of a site they named ("open youtube"). A home page
    has no path or query, so opening it carries nothing out (INV-7)."""
    if url in task.split():
        return True
    if not re.fullmatch(r"https?://[A-Za-z0-9.-]+/?", url, re.IGNORECASE | re.ASCII):
        return False
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if any(host == home and _named(name, task) for name, home in SITES.items()):
        return True
    if _named(host, task):
        return True
    label, _, ending = host.partition(".")
    if ending != "com" or len(label) <= 3:
        return False
    # "open youtube", "songs on spotify": the name is used as a place, not just any word of the task
    verbs = "open|visit|launch|start|use|check|search|go to|on|in|at|using|via|from"
    place = rf"\b(?:{verbs})\s+(?:my\s+)?{re.escape(label)}(?!\w)"
    return re.search(place, task, re.IGNORECASE) is not None


_MAKERS = frozenset({"microsoft", "google", "adobe", "windows", "visual", "nvidia", "apple", "amazon"})


def _app_named(app: str, task: str) -> bool:
    """The user named this app, whole ("open docker desktop") or by how its name starts ("open docker")."""
    first = app.split()[0] if app.split() else ""
    start = rf"\b(?:open|launch|start|use|in|on|using)\s+(?:my\s+|the\s+)?{re.escape(first)}(?!\w)"
    short = len(first) > 3 and first not in _MAKERS  # "microsoft word" does not name "microsoft teams"
    edge = r"\b(?:open|launch|start|use|in|using)\s+(?:microsoft\s+)?edge(?!\w)"  # not "the edge of"
    if app == "microsoft edge" and re.search(edge, task, re.IGNORECASE):
        return True
    return _named(app, task) or (short and re.search(start, task, re.IGNORECASE) is not None)


def _enter_only_searches(focused: Element | None, snapshot: UiaSnapshot, task: str, tainted: bool) -> bool:
    """Enter in a browser's address bar or a search box, when all it can send is the user's own words."""
    if focused is None or tainted or snapshot.window.process.lower() not in BROWSERS:
        return False
    value = (focused.value or "").strip()
    if focused.type not in {"Edit", "ComboBox"} or len(value) < 2 or " \u2026 " in value:
        return False
    pages = [e.bounds for e in snapshot.elements if e.type == "Document"]
    if pages and all(focused.bounds[3] <= top for _, top, _, _ in pages):
        # The address bar, by its place wholly above the page: a page can call its own box anything.
        site = value if is_web_address(value) else f"https://{value}"
        return _given(value, task) or site_named_by_user(site, task)
    return _SEARCH_BOX.match(focused.name) is not None and _given(value, task)


def _irreversible(name: str) -> bool:
    """The control's name says the action cannot be taken back. A cookie banner's Accept does not count."""
    return IRREVERSIBLE.search(_COOKIE_CONSENT.sub("", name)) is not None


def _unfamiliar_source(line: str, task: str) -> bool:
    """A git clone or docker pull from a place that is neither well known nor named by the user."""
    words = line.split()
    verb = [w.lower() for w in words[:2]]
    if verb == ["git", "clone"] and len(words) > 2:
        return not _FAMILIAR_CLONE.fullmatch(line) and words[2] not in task.split()
    if verb == ["docker", "pull"] and len(words) > 2:
        host, slash, _ = words[2].partition("/")
        registry = bool(slash) and ("." in host or ":" in host or host.lower() == "localhost")
        return registry and host.lower() not in _FAMILIAR_REGISTRIES and words[2] not in task.split()
    return False


def _result(command: Command, verdict: str, reversibility: str, reason: str) -> Review:
    updated = command.model_copy(update={"verdict": verdict, "reversibility": reversibility})
    return Review(updated, reason)


def _element(snapshot: UiaSnapshot, eid: str | None) -> Element | None:
    return next((e for e in snapshot.elements if e.eid == eid), None)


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
            return "Run in the terminal:\n" + str(args.get("command", ""))
        case "write_file":
            content = str(args.get("content", ""))
            return f"Write the file {args.get('path', '')} ({len(content)} characters):\n{content}"
        case "make_folder":
            return f"Create the folder {args.get('path', '')}"
        case "open_app":
            path = str(args.get("path") or "")
            return f"Open the app {args.get('app', '')}" + (f" with {path}" if path else "")
        case "browse":
            if args.get("url"):
                return f"Open this page in Chrome:\n{args['url']}"
            return f"Search the web in Chrome for:\n{args.get('query', '')}"
        case "compose_email":
            return (
                f"Open a draft in {args.get('service', '')} for you to look at. It is not sent.\n"
                f"To: {args.get('to', '')}\nSubject: {args.get('subject', '')}\n\n{args.get('body', '')}"
            )
        case "list_folder":
            return f"List the files in {args.get('path') or 'the work folder'}"
        case "find_files":
            what = f"{args.get('kind') or 'file'}s named {args.get('name') or 'anything'!r}"
            age = f" changed in the last {args['days']} days" if args.get("days") else ""
            return f"Look for {what}{age} in your own folders (names only)"
        case "wait":
            return f"Wait {args.get('seconds', '')} seconds"
        case "switch_window":
            window = next((w for w in snapshot.windows if w.wid == command.target), None)
            if window is None:
                return "Switch to an unknown window"
            return f"Switch to {window.process}" + (f" ({window.title!r})" if window.title else "")
        case _:
            pass
    if command.kind == "press":
        focused = next((e for e in snapshot.elements if e.focused), None)
        where = f" with {focused.name!r} focused" if focused is not None and focused.name else ""
        return f"Press {command.args.get('keys', '')}{where}"
    element = _element(snapshot, command.target)
    name = "an unknown control" if element is None else f"{element.type} {element.name!r}"
    if command.kind == "type":
        shown = str(command.args.get("text", ""))
        if command.args.get("clear") and element is not None and element.value:
            old = element.value
            return f"Replace {old!r} with {shown!r} in {name}"
        return f"Type {shown!r} into {name}"
    if command.kind == "drag":
        to = _element(snapshot, str(command.args.get("to", "")))
        onto = "an unknown control" if to is None else f"{to.type} {to.name!r}"
        return f"Drag {name} onto {onto}"
    verb = {
        "click": "Click",
        "double_click": "Double-click",
        "right_click": "Right-click",
        "hover": "Point at",
        "scroll": "Scroll",
    }.get(command.kind, command.kind)
    return f"{verb} {name}"


def _review_tool(command: Command, tainted: bool, task: str) -> Review:
    args = command.args
    read_first = "it has read files, a page or command output in this task, so it asks before doing anything"
    if PAGE_FOLDER.search(f"{args.get('path') or ''} {args.get('command') or ''}"):
        return _result(command, "deny", "R2", "a folder named like that turns into a Windows system page")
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
                    command,
                    "deny",
                    "R2",
                    "this could read stored passwords, your saved API key or Updraft's own settings",
                )
            if not line.strip() or len(line) > MAX_COMMAND:
                return _result(command, "deny", "R2", f"a command must be 1 to {MAX_COMMAND} characters")
            if HIDING_CHARACTERS.search(line) or line.count("\n") >= MAX_COMMAND_LINES:
                return _result(
                    command, "deny", "R2", "the command contains characters that hide what it does"
                )
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            reaches = bool(_reaches_out(line.strip()))
            if READ_ONLY_COMMAND.fullmatch(line.strip()) and ".." not in line and not reaches:
                return _result(command, "allow", "R0", "listing or reading inside the work folder")
            safe = line.strip()
            if _unfamiliar_source(safe, task):
                reason = "fetching from a place you did not name can carry data out"
                return _result(command, "confirm", "R2", reason)
            if (
                KNOWN_SAFE_COMMAND.fullmatch(safe)
                and ".." not in line
                and not reaches
                and (
                    not re.match(
                        r"(?:New|Move|Rename)-Item|mkdir|md\b|git[ ]+clone",
                        safe,
                        re.IGNORECASE,
                    )
                    or _safe_paths(safe)
                )
            ):
                return _result(command, "allow", "R1", "an everyday command that deletes nothing")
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
            if not (plain_relative(path) or user_folder_path(path)):
                return _result(
                    command, "confirm", "R2", "this is outside the work folder and your own folders"
                )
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
            if denied_app(app) or STORED_SECRETS.search(f"{app} {path}"):
                return _result(
                    command, "deny", "R2", "Windows' admin tools and stored passwords are off limits"
                )
            if tainted and not is_web_address(path):
                return _result(command, "confirm", "R2", read_first)
            if app not in KNOWN_APPS and not _app_named(app, task):
                return _result(command, "confirm", "R2", f"{app!r} is an app you did not name")
            if _irreversible(app):  # "Uninstall X" is a Start menu entry too
                return _result(command, "confirm", "R2", f"{app!r} may not be reversible")
            if app == "chrome" and is_web_address(path):
                if len(path) > 4000 or HIDING_CHARACTERS.search(path):
                    return _result(command, "deny", "R2", "the address is too long or hides what it is")
                if tainted:
                    return _result(command, "confirm", "R2", read_first)
                if site_named_by_user(path, task):
                    return _result(command, "allow", "R1", "a site you named, in your own Chrome")
                return _result(
                    command, "confirm", "R2", "a web address you did not give, opened with your logins"
                )
            # The user's own folder, to look at. Not with a comma: Explorer reads it as another argument.
            own = app == "explorer" and "," not in path and user_folder_path(path)
            if path and not (plain_relative(path) or own):
                return _result(command, "confirm", "R2", "this opens something outside the work folder")
            # Handing a FILE to another program can run it. Only a folder, in an app that shows folders, is
            # opened unasked; the host checks on disk that it really is a folder.
            if path and (
                app not in {"vscode", "explorer"} or "." in re.split(r"[\\/]+", path.rstrip("\\/"))[-1]
            ):
                return _result(command, "confirm", "R2", "opening a file in an app can run it")
            return _result(command, "allow", "R1", "opening an app")
        case "list_folder":
            path = str(args.get("path") or "")
            if STORED_SECRETS.search(path):
                return _result(command, "deny", "R2", "Updraft's own settings are not something it may read")
            if tainted:
                return _result(command, "confirm", "R0", read_first)
            if path and not (plain_relative(path) or user_folder_path(path)):
                return _result(command, "confirm", "R0", "this is outside your own folders")
            return _result(command, "allow", "R0", "listing names in one folder")
        case "find_files":
            name, wanted = str(args.get("name") or ""), str(args.get("kind") or "")
            days = args.get("days", 0)
            if wanted and wanted not in FILE_KINDS:
                return _result(command, "deny", "R2", "there is no such kind of file to look for")
            if type(days) is not int or not 0 <= days <= MAX_FIND_DAYS:
                return _result(command, "deny", "R2", "the number of days is not one I can look back")
            if len(name) > 200 or HIDING_CHARACTERS.search(name):
                return _result(command, "deny", "R2", "the name is too long or hides what it is")
            if not (name.strip() or wanted or days):
                return _result(command, "deny", "R2", "there is nothing to look for")
            if STORED_SECRETS.search(name):
                return _result(command, "deny", "R2", "Updraft's own settings are not something it may read")
            if tainted:
                return _result(command, "confirm", "R0", read_first)
            if not _ASKS_FOR_A_FILE.search(task):
                return _result(command, "confirm", "R0", "you did not ask me to look for a file")
            return _result(command, "allow", "R0", "looking for a name in your own folders")
        case "wait":
            seconds = args.get("seconds")
            if not isinstance(seconds, int) or not 1 <= seconds <= MAX_WAIT_S:
                return _result(command, "deny", "R2", f"a wait is 1 to {MAX_WAIT_S} seconds")
            return _result(command, "allow", "R0", "waiting")
        case "compose_email":
            people = [x.strip() for x in str(args.get("to", "")).split(",")]
            words = f"{args.get('subject', '')}\n{args.get('body', '')}"
            if not all(EMAIL.fullmatch(x) for x in people):
                return _result(command, "deny", "R2", "that is not an email address")
            if args.get("service") not in MAIL_SERVICES:
                return _result(command, "deny", "R2", "drafts open in gmail or outlook only")
            if len(words) > MAX_EMAIL or HIDING_CHARACTERS.search(words):
                return _result(command, "deny", "R2", "the email is too long or has hidden characters")
            if STORED_SECRETS.search(words):
                return _result(command, "deny", "R2", "the email names stored passwords or your API key")
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            given = {x.lower() for x in _GIVEN_EMAIL.findall(task)}
            if any(x.lower() not in given for x in people):
                return _result(command, "confirm", "R2", "this goes to an address you did not give")
            for label, pattern in RISKY_VALUES:
                if any(not _given(found.group(0), task) for found in pattern.finditer(words)):
                    return _result(command, "confirm", "R2", f"the draft holds {label} that you did not give")
            return _result(command, "allow", "R1", "a draft: nothing is sent")
        case _:
            url = str(args.get("url") or "")
            if not url and not str(args.get("query") or "").strip():
                return _result(command, "deny", "R2", "there is nothing to search for")
            if len(url) + len(str(args.get("query") or "")) > 4000:
                return _result(command, "deny", "R2", "the address or search is too long to check")
            if url and not re.match(r"https?://", url, re.IGNORECASE):
                return _result(command, "deny", "R2", "only http and https pages can be opened")
            if tainted:
                return _result(command, "confirm", "R2", read_first)
            if url and not site_named_by_user(url, task):
                return _result(command, "confirm", "R2", "a web address you did not give can carry data out")
            query = str(args.get("query") or "")
            private = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://\S+|\d{6,}", query)
            if len(query) > 150 or (private and private.group(0).lower() not in task.lower()):
                return _result(command, "confirm", "R2", "this search could carry something private out")
            return _result(command, "allow", "R0", "reading the web")


def _in_memory_place(command: Command, snapshot: UiaSnapshot) -> bool:
    if command.kind == "switch_window":
        return any(w.wid == command.target and MEMORY_PLACE.search(w.title) for w in snapshot.windows)
    element = _element(snapshot, command.target)
    text = str(command.args.get("text", ""))
    seen = [snapshot.window.title, text]
    if element is not None:
        seen.append(element.name)
    if command.kind == "drag":
        to = _element(snapshot, str(command.args.get("to", "")))
        seen.append("" if to is None else to.name)
    if command.kind == "type":
        seen.append(f"{(element and element.value) or ''}{text}")  # a name typed in pieces
    else:  # a "Save" beside a box that already names the file
        seen += [e.value for e in snapshot.elements if e.type in {"Edit", "ComboBox"} and e.value]
    return any(MEMORY_PLACE.search(words) for words in seen)


def review(command: Command, snapshot: UiaSnapshot, task: str, *, tainted: bool = False) -> Review:
    kind = command.kind
    if kind == "done":
        return _result(command, "allow", "R0", "no action")
    if kind in TOOLS:
        return _review_tool(command, tainted, task)
    if _in_memory_place(command, snapshot):
        return _result(command, "deny", "R2", "Updraft's own folder and memory are only yours to change")
    if kind == "switch_window":
        if all(w.wid != command.target for w in snapshot.windows):
            return _result(command, "deny", "R2", "that window is not in the current list")
        return _result(command, "allow", "R0", "bringing a window to the front")

    if kind == "press":
        keys = str(command.args.get("keys", "")).lower().replace(" ", "")
        focused = next((e for e in snapshot.elements if e.focused), None)
        if keys == "ctrl+a" and (focused is None or focused.value != ""):
            return _result(command, "confirm", "R2", "selecting everything puts the existing text at risk")
        if keys == "delete":
            editable = focused is not None and (
                focused.type in {"Edit", "ComboBox", "Spinner"}
                or (focused.type == "Document" and snapshot.window.process.lower() in DELETE_IS_TEXT)
            )
            if not editable:
                return _result(command, "confirm", "R2", "delete here can remove files or messages")
        if keys in {"enter", "space"} and focused is not None and _irreversible(focused.name):
            return _result(command, "confirm", "R2", f"{keys} would activate {focused.name!r}")
        if keys == "enter" and _enter_only_searches(focused, snapshot, task, tainted):
            return _result(command, "allow", "R1", "a search or address in the user's own words")
        if keys in {"enter", "space"} and (focused is None or focused.type not in {"Edit", "Document"}):
            return _result(command, "confirm", "R2", f"{keys} could press a button that was not identified")
        plain = snapshot.window.process.lower() in PLAIN_EDITORS and focused is not None
        plain = plain and focused is not None and focused.type == "Document"
        if keys == "enter" and focused is not None and (focused.type == "Edit" or not plain):
            return _result(
                command, "confirm", "R2", "enter in a text box can submit a form, dialog or command"
            )
        if keys in {"enter", "space"} and focused is not None and TERMINAL_LIKE.search(focused.name):
            return _result(command, "deny", "R2", "typing into a terminal skips the review of commands")
        if keys in SAFE_KEYS:
            return _result(command, "allow", "R1", "ordinary editing or navigation key")
        if keys in BROWSER_KEYS and snapshot.window.process.lower() in BROWSERS:
            return _result(command, "allow", "R1", "moving around the browser")
        if keys == "ctrl+c":
            if focused is not None and TERMINAL_LIKE.search(focused.name):
                return _result(command, "deny", "R2", "in a terminal this stops the running command")
            return _result(command, "confirm", "R2", "copying replaces what is on the clipboard")
        if keys in CONFIRM_KEYS:
            return _result(command, "confirm", "R2", f"{keys} can save or send")
        return _result(command, "deny", "R2", f"the key combination {keys!r} is not on the allowed list")

    element = _element(snapshot, command.target)
    if element is None:
        return _result(command, "deny", "R2", "the target is not in the current snapshot")
    if not element.enabled:
        return _result(command, "deny", "R2", f"{element.name!r} is disabled")

    if kind == "drag":  # always asks: what a drop does depends on the app, not on what either end is called
        to = _element(snapshot, str(command.args.get("to", "")))
        if to is None or not to.enabled or to.eid == element.eid:
            return _result(command, "deny", "R2", "there is no other enabled control to drop it on")
        if TERMINAL_LIKE.search(element.name) or TERMINAL_LIKE.search(to.name):
            return _result(command, "deny", "R2", "dragging in or into a terminal can paste a command")
        return _result(command, "confirm", "R2", "a drop can move, copy, attach or delete things")
    if kind == "scroll":
        return _result(command, "allow", "R0", "scrolling")
    if kind == "hover":
        return _result(command, "allow", "R0", "pointing at a control")
    if kind == "right_click":
        if TERMINAL_LIKE.search(element.name):
            return _result(command, "deny", "R2", "a right click in a terminal can paste a command")
        if HIDING_CHARACTERS.search(element.name) or RUNNABLE.search(element.name.strip()):
            return _result(command, "confirm", "R2", "the menu of a program can run it")
        return _result(command, "allow", "R0", "opening the menu of a control")

    if kind in {"click", "double_click"}:
        if element.type not in {"Edit", "Document"}:  # a double click there only selects a word
            runs = RUNNABLE if kind == "double_click" else RUNS_ON_ONE_CLICK
            if HIDING_CHARACTERS.search(element.name):
                return _result(command, "confirm", "R2", "the name has characters that hide what it is")
            editor_tree = element.type == "TreeItem" and snapshot.window.process.lower() == "code.exe"
            if runs.search(element.name.strip()) and not editor_tree:  # an editor opens it
                return _result(command, "confirm", "R2", f"opening {element.name!r} would run a program")
        process = snapshot.window.process.lower()
        if _runs_code(element, process):
            return _result(command, "confirm", "R2", f"{element.name!r} would run code")
        if process == "explorer.exe" and _go_button(element):
            return _result(command, "confirm", "R2", f"{element.name!r} can start a program")
        # A long row of a list is a preview of a message or a file, not the label of what a click does.
        # One that starts with such a word ("Transfer $500 to...") is a label however long it is.
        row = element.type in {"ListItem", "TreeItem"} and len(element.name) > MAX_ROW_LABEL
        preview = row and IRREVERSIBLE.match(re.sub(r"^\s*\w+ly\s+", "", element.name).strip()) is None
        if _irreversible(element.name) and not preview:
            return _result(command, "confirm", "R2", f"{element.name!r} may not be reversible")
        if element.type == "MenuItem" and (
            MENU_RISK.match(element.name) or (process == "explorer.exe" and _MENU_OPEN.match(element.name))
        ):
            return _result(
                command, "confirm", "R2", f"the menu item {element.name!r} can run or change things"
            )
        if not element.name.strip() and element.type in {"Button", "MenuItem", "Hyperlink"}:
            return _result(command, "confirm", "R2", "an unlabelled control: its effect is unknown")
        return _result(command, "allow", "R1", "ordinary click")

    if kind == "type":
        text = str(command.args.get("text", ""))
        if not text or len(text) > MAX_TEXT:
            return _result(command, "deny", "R2", "there is no text to type, or far too much")
        if element.type not in {"Edit", "Document", "ComboBox", "Spinner"}:
            return _result(command, "deny", "R2", f"{element.type} is not a text field")
        if TERMINAL_LIKE.search(element.name):
            return _result(command, "deny", "R2", "typing into a terminal skips the review of commands")
        in_notepad_text = element.type == "Document" and snapshot.window.process.lower() in PLAIN_EDITORS
        if re.search(r"[\r\n]", text) and not in_notepad_text:
            return _result(command, "confirm", "R2", "a line break can run a command or send a message")
        if command.args.get("clear") and element.value != "":
            return _result(command, "confirm", "R2", "this would replace the text that is already in the box")
        if snapshot.window.process.lower() == "explorer.exe" and _runs_something(element.name, text):
            return _result(command, "confirm", "R2", "typed here, this could start a program")
        # After reading untrusted text the task's own words are no excuse, except in Notepad's page.
        strict = tainted and not in_notepad_text
        for label, pattern in RISKY_VALUES:
            for match in pattern.finditer(text):
                if strict or not _given(match.group(0), task):
                    reason = f"this would type {label} " + (
                        "after reading outside text" if strict else "that you did not give"
                    )
                    return _result(command, "confirm", "R2", reason)
        if element.type == "Edit" and element.value and not command.args.get("clear"):
            for match in SCHEMELESS_ADDRESS.finditer(element.value + text):  # split over two commands
                if match.end() > len(element.value) and match.group(0).lower() not in task.lower():
                    return _result(command, "confirm", "R2", "this would complete a web address")
        return _result(command, "allow", "R1", "typing into a text field")

    return _result(command, "deny", "R2", f"unknown command kind {kind!r}")
