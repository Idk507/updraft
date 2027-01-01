"""Where the user's own Desktop, Documents and so on really are. OneDrive and company settings move them, and
often leave the old, empty folder behind, so ``~/Desktop`` alone can be a folder the user never sees."""

from __future__ import annotations

import ctypes
import os
import re
import sys
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

# https://learn.microsoft.com/windows/win32/shell/knownfolderid
_IDS = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_PROFILE = "5E6C858F-0E22-4760-9AFE-EA3317B67173"
_NAMES = "|".join(_IDS)
_PATH = re.compile(
    rf"(~|%USERPROFILE%|\$env:USERPROFILE|\$HOME)[\\/]({_NAMES})(?=[\\/]|$)(.*)",
    re.IGNORECASE | re.DOTALL | re.ASCII,
)
# A quoted string is taken whole, so a path in the middle of a sentence is left alone.
_WORD = re.compile(
    rf"""'[^']*'|"[^"]*"|(?<![^\s;|(,])(?:~|\$env:USERPROFILE|\$HOME)[\\/](?:{_NAMES})"""
    r"""(?:[\\/][^\s'"`$();|&<>,{}]*)?(?=[\s;|),]|$)""",
    re.IGNORECASE | re.ASCII,  # ASCII: no lookalike letters
)


# Where PowerShell and we could disagree on where a string starts or ends: escapes, comments, curly quotes,
# here-strings, the stop-parsing sign, ${...} and $(...). No line that runs without a card has any of them.
_UNSURE = re.compile(r"[`#\u2018-\u201e]|@['\"]|--%|\$[({]")


def _known(folder_id: str) -> Path | None:
    """SHGetKnownFolderPath: https://learn.microsoft.com/windows/win32/api/shlobj_core/"""
    shell32 = ctypes.WinDLL("shell32")
    ole32 = ctypes.WinDLL("ole32")
    get = shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    get.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    found = ctypes.c_void_p()
    try:
        if get(uuid.UUID(folder_id).bytes_le, 0, None, ctypes.byref(found)) != 0 or not found.value:
            return None
        return Path(ctypes.wstring_at(found.value))
    finally:
        ole32.CoTaskMemFree(found)  # also after a failure, as its documentation asks


def real(home: Path) -> dict[str, Path]:
    """Each folder's real place. With a stand-in home, as in tests, always the folders inside that home."""
    plain = {name: home / name for name in _IDS}
    if sys.platform != "win32":
        return plain
    profile = _known(_PROFILE)
    if profile is None or profile.resolve() != home.resolve():
        return plain
    return {name: _known(folder_id) or plain[name] for name, folder_id in _IDS.items()}


def is_company(folder: Path) -> bool:
    """Inside a work or school OneDrive, whatever its folder is called. Windows names it in this variable."""
    company = os.environ.get("OneDriveCommercial")
    if not company:
        return False
    return Path(os.path.normcase(folder)).is_relative_to(os.path.normcase(company))


def is_private(folder: Path, home: Path) -> bool:
    """On this PC and in the user's own space: not a network share, and not a company's OneDrive or
    SharePoint, where a new file reaches other people."""
    inside = folder.is_relative_to(home) and folder != home
    named = any(part.lower().startswith("onedrive - ") for part in folder.parts)
    return inside and not named and not is_company(folder)


def expand(path: str, places: Mapping[str, Path]) -> str:
    """``~/Desktop/a`` as a full path. Any other path comes back unchanged."""
    match = _PATH.fullmatch(path.strip())
    if match is None:
        return path
    return f"{places[match[2].capitalize()]}{match[3]}"


def expand_line(line: str, places: Mapping[str, Path], used: Callable[[str], None] = lambda _: None) -> str:
    """The same for every whole word or quoted string of a PowerShell line. A line whose strings we may read
    differently from PowerShell is left as it is: a change there could turn text into code."""
    if _UNSURE.search(line):
        return line

    def swap(word: re.Match[str]) -> str:
        text = word[0]
        quoted = text[0] in "'\""
        inner = text[1:-1] if quoted else text
        match = _PATH.fullmatch(inner)
        if match is None or (text[0] == "'" and match[1] != "~") or (text[0] == '"' and "$" in match[3]):
            return text  # PowerShell does not expand a variable in single quotes, so neither do we
        if quoted and {line[word.start() - 1 : word.start()], line[word.end() : word.end() + 1]} & {"'", '"'}:
            return text  # part of a longer string: '' inside '...'
        used(match[2].capitalize())
        # PowerShell also ends a '...' string at a curly quote, so those are doubled too.
        full = re.sub("(['\u2018-\u201b])", r"\1\1", expand(inner, places))
        return f"'{full}'"

    return _WORD.sub(swap, line)


def left_behind(line: str, places: Mapping[str, Path], home: Path) -> list[str]:
    """Moved folders that a line left as it is still names: there ``~/Desktop`` is the old one."""
    if not _UNSURE.search(line):
        return []
    named = {name.capitalize() for name in re.findall(rf"[\\/]({_NAMES})\b", line, re.IGNORECASE | re.ASCII)}
    return sorted(name for name in named if places[name] != home / name)


def short(path: Path, places: Mapping[str, Path]) -> str:
    """A path as the planner should write it again: ``~/Desktop/a`` rather than where that really is."""
    for name, place in sorted(places.items(), key=lambda item: -len(item[1].parts)):
        if path.is_relative_to(place):
            return "/".join(["~", name, *path.relative_to(place).parts])
    return str(path)
