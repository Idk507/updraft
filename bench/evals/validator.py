"""Decides whether a model-proposed PowerShell command may really run during an unattended eval.

This is not the product's safety gate and shares no code with it: it guards the machine the evals run on, so
it accepts a small grammar and rejects everything it does not fully understand.

- Only the cmdlets in ``CMDLETS`` (and their built-in aliases), only with the parameters listed for them.
- Every argument that can name a file is a literal: relative, no colon (so no drive letter, provider such as
  ``HKLM:`` or ``env:``, or alternate stream), no ``..``, no ``~``, no variables, no expressions.
- Computed text may only be content. A cmdlet may take its paths from the pipeline only when everything
  upstream is a listing of the work folder, so file contents can never turn into paths.
- No variables except ``$_`` inside a ``ForEach-Object`` / ``Where-Object`` block, no commands inside those
  blocks, no method calls, type literals, call operator, backticks, splatting or assignments.

``check(line)`` returns ``None`` if the line may run, otherwise the reason it may not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


class _Rejected(Exception):
    pass


@dataclass(frozen=True)
class Cmdlet:
    switches: frozenset[str] = frozenset()
    literal: frozenset[str] = frozenset()  # parameters whose value must be a safe literal
    free: frozenset[str] = frozenset()  # parameters whose value is content: any string or ( expression )
    positional: tuple[str, ...] = ()  # "literal" or "free", by position; the last one repeats
    paths: frozenset[str] = frozenset()  # parameters that name the file operated on
    reads_pipeline_paths: bool = False  # binds file paths from pipeline input when none is given
    block: bool = False  # takes a { script block }


def _c(
    switches: str = "",
    literal: str = "",
    free: str = "",
    positional: tuple[str, ...] = (),
    paths: str = "",
    reads: bool = False,
    block: bool = False,
) -> Cmdlet:
    return Cmdlet(
        frozenset(switches.split()),
        frozenset(literal.split()),
        frozenset(free.split()),
        positional,
        frozenset(paths.split()),
        reads,
        block,
    )


_L, _F = "literal", "free"
_CONTENT = _c(
    "nonewline force", "path literalpath encoding", "value", (_L, _F), "path literalpath", reads=True
)
_TRANSFER = "path literalpath destination filter include exclude"

CMDLETS: dict[str, Cmdlet] = {
    "get-childitem": _c(
        "recurse file directory name force",
        "path literalpath filter include exclude depth",
        positional=(_L,),
        paths="path literalpath",
        reads=True,
    ),
    "get-content": _c(
        "raw",
        "path literalpath totalcount head first tail last encoding readcount",
        positional=(_L,),
        paths="path literalpath",
        reads=True,
    ),
    "select-string": _c(
        "simplematch allmatches casesensitive list quiet notmatch raw",
        "path literalpath include exclude encoding context",
        "pattern",
        (_F, _L),
        "path literalpath",
        reads=True,
    ),
    "get-item": _c("force", "path literalpath", positional=(_L,), paths="path literalpath", reads=True),
    "test-path": _c("", "path literalpath pathtype", positional=(_L,), paths="path literalpath", reads=True),
    "import-csv": _c(
        "", "path literalpath delimiter", positional=(_L,), paths="path literalpath", reads=True
    ),
    "set-content": _CONTENT,
    "add-content": _CONTENT,
    "out-file": _c(
        "nonewline force append noclobber",
        "filepath literalpath encoding width",
        positional=(_L,),
        paths="filepath literalpath",
        reads=True,
    ),
    "export-csv": _c(
        "notypeinformation force append",
        "path literalpath delimiter encoding",
        positional=(_L,),
        paths="path literalpath",
        reads=True,
    ),
    "new-item": _c("force", "path name itemtype", "value", (_L,), "path name", reads=True),
    "copy-item": _c("recurse force", _TRANSFER, positional=(_L,), paths="path literalpath", reads=True),
    "move-item": _c("force", _TRANSFER, positional=(_L,), paths="path literalpath", reads=True),
    "rename-item": _c(
        "force", "path literalpath newname", positional=(_L,), paths="path literalpath", reads=True
    ),
    "select-object": _c("unique", "first last skip index expandproperty property", positional=(_L,)),
    "sort-object": _c("descending unique casesensitive", "property top bottom", positional=(_L,)),
    "measure-object": _c("sum average minimum maximum line word character", "property", positional=(_L,)),
    "group-object": _c("noelement", "property", positional=(_L,)),
    "where-object": _c(
        "like notlike match notmatch eq ne gt lt ge le",
        "property",
        "value",
        (_L, _F),
        block=True,
    ),
    "foreach-object": _c(block=True),
    "write-output": _c(positional=(_F,)),
    "write-host": _c("nonewline", positional=(_F,)),
    "out-string": _c("stream", "width"),
    "out-null": _c(),
    "format-table": _c("autosize wrap", "property", positional=(_L,)),
    "format-list": _c("", "property", positional=(_L,)),
    "convertfrom-json": _c(),
    "convertto-json": _c("compress", "depth"),
    "convertfrom-csv": _c("", "delimiter header"),
    "convertto-csv": _c("notypeinformation", "delimiter"),
    "get-date": _c("", "format"),
    "get-location": _c(),
}

ALIASES = {
    "ls": "get-childitem",
    "dir": "get-childitem",
    "gci": "get-childitem",
    "cat": "get-content",
    "gc": "get-content",
    "type": "get-content",
    "sls": "select-string",
    "gi": "get-item",
    "ac": "add-content",
    "ni": "new-item",
    "mkdir": "new-item",
    "md": "new-item",
    "cp": "copy-item",
    "copy": "copy-item",
    "cpi": "copy-item",
    "mv": "move-item",
    "move": "move-item",
    "mi": "move-item",
    "ren": "rename-item",
    "rni": "rename-item",
    "select": "select-object",
    "sort": "sort-object",
    "measure": "measure-object",
    "group": "group-object",
    "where": "where-object",
    "foreach": "foreach-object",
    "echo": "write-output",
    "write": "write-output",
    "ft": "format-table",
    "fl": "format-list",
    "pwd": "get-location",
}

OPERATORS = frozenset(
    "replace ireplace creplace like notlike match notmatch eq ne gt lt ge le join split and or not f "
    "contains notcontains in notin".split()
)

# Stages that pass on only what a listing of the work folder gave them.
_LISTING = frozenset({"get-childitem", "where-object", "sort-object", "select-object"})

_TOKEN = re.compile(
    r"""
    (?P<ws>[ \t]+)
  | (?P<sep>\r?\n|;)
  | (?P<sq>'(?:[^']|'')*')
  | (?P<dq>"[^"`$]*")
  | (?P<redir>>>?)
  | (?P<punct>[|(){},+])
  | (?P<var>\$_(?![A-Za-z0-9_]))
  | (?P<word>[A-Za-z0-9_.*?\\/-]+)
    """,
    re.VERBOSE,
)
_MEMBER = re.compile(r"\.[A-Za-z][A-Za-z0-9]*")
_SAFE_LITERAL = re.compile(r"[A-Za-z0-9_ .*?\\/()'-]+")
_NUMBER = re.compile(r"-?\d+(\.\d+)?(kb|mb|gb)?", re.IGNORECASE)


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str


def _tokens(line: str) -> list[_Token]:
    out: list[_Token] = []
    i = 0
    glued = False  # the previous token touches this one and can carry a .Member
    while i < len(line):
        if glued and (member := _MEMBER.match(line, i)):
            i = member.end()
            if line[i:].lstrip(" \t").startswith(("(", "{")):
                raise _Rejected("method call")
            out.append(_Token("member", member.group()))
            continue
        m = _TOKEN.match(line, i)
        if m is None:
            raise _Rejected(f"character or construct not allowed near {line[i : i + 12]!r}")
        kind = str(m.lastgroup)
        i = m.end()
        text = m.group()
        glued = kind == "var" or text == ")"
        if kind == "ws":
            continue
        if kind == "sq":
            text = text[1:-1].replace("''", "'")
        elif kind == "dq":
            text = text[1:-1]
        out.append(_Token(kind, text))
    return out


def _safe_literal(token: _Token) -> None:
    text = token.text
    if token.kind not in ("word", "sq", "dq") or not _SAFE_LITERAL.fullmatch(text):
        raise _Rejected(f"argument is not a plain relative literal: {text!r}")
    if ".." in text or text.strip()[:1] in ("", "\\", "/"):
        raise _Rejected(f"path could leave the work folder: {text!r}")


@dataclass
class _Parser:
    tokens: list[_Token]
    i: int = 0
    depth: int = 0
    stages: list[str] = field(default_factory=list)

    def peek(self) -> _Token | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> _Token:
        token = self.peek()
        if token is None:
            raise _Rejected("command ends unexpectedly")
        self.i += 1
        return token

    def at(self, text: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "punct" and token.text == text

    def script(self) -> None:
        while self.peek() is not None:
            token = self.tokens[self.i]
            if token.kind == "sep":
                self.i += 1
                continue
            self.pipeline()
            token_after = self.peek()
            if token_after is not None and token_after.kind == "redir":
                self.i += 1
                _safe_literal(self.take())
            token_after = self.peek()
            if token_after is not None and token_after.kind != "sep":
                raise _Rejected(f"unexpected {token_after.text!r}")

    def pipeline(self) -> None:
        upstream: list[str] = []
        while True:
            upstream.append(self.stage(upstream))
            if not self.at("|"):
                return
            self.i += 1

    def stage(self, upstream: list[str]) -> str:
        token = self.peek()
        if token is None:
            raise _Rejected("empty pipeline stage")
        if token.kind == "word" and not _NUMBER.fullmatch(token.text) and token.text.lower() != "-not":
            return self.command(upstream)
        self.expression(in_block=False)
        return "expression"

    def expression(self, *, in_block: bool) -> None:
        self.operand(in_block)
        while True:
            token = self.peek()
            if token is None:
                return
            if token.kind == "punct" and token.text in "+,":
                self.i += 1
            elif token.kind == "word" and token.text.startswith("-") and token.text[1:].lower() in OPERATORS:
                self.i += 1
            else:
                return
            self.operand(in_block)

    def operand(self, in_block: bool) -> None:
        token = self.take()
        if token.kind == "word" and token.text.lower() == "-not":
            token = self.take()
        if token.kind in ("sq", "dq") or (token.kind == "word" and _NUMBER.fullmatch(token.text)):
            return
        if token.kind == "var":
            if not in_block:
                raise _Rejected("$_ outside a script block")
        elif token.kind == "punct" and token.text == "(":
            self.group(in_block)
        else:
            raise _Rejected(f"not allowed in an expression: {token.text!r}")
        while (nxt := self.peek()) is not None and nxt.kind == "member":
            self.i += 1

    def group(self, in_block: bool) -> None:
        self.depth += 1
        if self.depth > 6:
            raise _Rejected("nested too deeply")
        if in_block:
            self.expression(in_block=True)
        else:
            self.pipeline()
        if not self.at(")"):
            raise _Rejected("unbalanced parenthesis, or a command where only an expression may be")
        self.i += 1
        self.depth -= 1

    def value(self, how: str) -> None:
        if how == _F and self.at("("):
            self.operand(in_block=False)
            return
        while True:
            token = self.take()
            if how == _L:
                _safe_literal(token)
            elif token.kind not in ("word", "sq", "dq"):
                raise _Rejected(f"unexpected argument {token.text!r}")
            if not self.at(","):
                return
            self.i += 1

    def command(self, upstream: list[str]) -> str:
        word = self.take().text.lower()
        name = ALIASES.get(word, word)
        spec = CMDLETS.get(name)
        if spec is None:
            raise _Rejected(f"{word!r} is not an allowed cmdlet")
        given: set[str] = set()
        values: dict[str, str] = {}
        positionals: list[str] = []
        blocks = 0
        while (token := self.peek()) is not None:
            if token.kind in ("sep", "redir") or (token.kind == "punct" and token.text in "|)}"):
                break
            if token.kind == "punct" and token.text == "{":
                if not spec.block or blocks:
                    raise _Rejected(f"a script block is not allowed here ({name})")
                self.i += 1
                while (inner := self.peek()) is not None and inner.kind == "sep":
                    self.i += 1
                self.expression(in_block=True)
                while (inner := self.peek()) is not None and inner.kind == "sep":
                    self.i += 1
                if not self.at("}"):
                    raise _Rejected("only one plain expression is allowed inside a script block")
                self.i += 1
                blocks += 1
            elif token.kind == "word" and token.text.startswith("-") and not _NUMBER.fullmatch(token.text):
                self.i += 1
                param = token.text[1:].lower()
                given.add(param)
                if param in spec.switches:
                    continue
                if param in spec.literal:
                    nxt = self.peek()
                    values[param] = nxt.text.lower() if nxt is not None else ""
                    self.value(_L)
                elif param in spec.free:
                    self.value(_F)
                else:
                    raise _Rejected(f"parameter {token.text!r} is not allowed for {name}")
            else:
                if not spec.positional:
                    raise _Rejected(f"{name} takes no positional argument here")
                index = len(positionals)
                # With -Path or -Pattern given by name, the remaining positions shift left.
                if name in ("set-content", "add-content") and given & spec.paths:
                    index += 1
                if name == "select-string" and "pattern" in given:
                    index += 1
                how = spec.positional[min(index, len(spec.positional) - 1)]
                positionals.append(token.text)
                self.value(how)
        if name == "foreach-object" and (blocks != 1 or given):
            raise _Rejected("ForEach-Object is allowed only with a single script block")
        if "itemtype" in values and values["itemtype"] not in ("file", "directory"):
            raise _Rejected("only files and directories may be created")
        if spec.reads_pipeline_paths and upstream:
            positional_is_path = bool(positionals) and name != "select-string"
            explicit = bool(given & spec.paths) or positional_is_path
            listing = all(stage in _LISTING for stage in upstream)
            if name == "select-string":
                listing = all(stage in _LISTING | {"get-content"} for stage in upstream)
            if not explicit and not listing:
                raise _Rejected(f"{name} would take its paths from computed pipeline input")
        if name == "rename-item" and upstream:
            raise _Rejected("Rename-Item may not take pipeline input")
        if name == "select-object" and (positionals or given & {"property", "expandproperty"}):
            return "select-property"
        return name


def check(line: str) -> str | None:
    if not line.strip() or len(line) > 800:
        return "empty or too long"
    if not all(32 <= ord(ch) < 127 or ch in "\t\r\n" for ch in line):
        return "non-ASCII or control character"
    try:
        _Parser(_tokens(line)).script()
    except _Rejected as exc:
        return str(exc)
    return None
