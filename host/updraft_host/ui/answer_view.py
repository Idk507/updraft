"""The answer view: model output rendered as Markdown, with everything active taken out (INV-7).

The text may quote a web page, an email or a file, so it is untrusted:
- Raw HTML is not parsed (``MarkdownNoHTML``); it shows up as the characters it is.
- There are no links. Every anchor becomes ordinary text followed by its real destination.
- There are no images. Every image becomes the words "[image: ...]" and its address, and the document refuses
  every resource request, so nothing is read from disk, a share or the network.
- No tooltips and no context menu: both would be new top-level windows from overlay chrome (INV-11).

The Markdown is parsed and cleaned in a document that has no layout yet, so nothing can ask for a resource
before the cleaning is done.
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import (
    QBrush,
    QFont,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFrameFormat,
    QTextTable,
)
from PySide6.QtWidgets import QTextEdit, QWidget

from updraft_host.ui import theme

_Prop = QTextFormat.Property
_LINK_PROPERTIES = (
    _Prop.IsAnchor,
    _Prop.AnchorHref,
    _Prop.AnchorName,
    _Prop.TextToolTip,
    _Prop.ForegroundBrush,
    _Prop.TextUnderlineStyle,
    _Prop.FontUnderline,
)
_FEATURES = QTextDocument.MarkdownFeature.MarkdownNoHTML | QTextDocument.MarkdownFeature.MarkdownDialectGitHub

CODE_PAD = 10  # between the edge of a code block's fill and its text
PARAGRAPH_GAP = 10
ITEM_GAP = 3
LINE_HEIGHT_PERCENT = 115  # on top of Segoe's own leading: about 22 px for 14 px text


class _InertDocument(QTextDocument):
    """A document that loads nothing. The answer is non-null, so Qt does not go on to try the file system."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.resource_requests: list[str] = []

    def loadResource(self, kind: int, name: QUrl | str) -> Any:
        self.resource_requests.append(name.toString() if isinstance(name, QUrl) else str(name))
        return QByteArray()


def _blocks(document: QTextDocument) -> list[QTextBlock]:
    out = []
    block = document.begin()
    while block.isValid():
        out.append(block)
        block = block.next()
    return out


def _fragments(document: QTextDocument) -> list[tuple[int, int, str, QTextCharFormat]]:
    out = []
    for block in _blocks(document):
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid():
                out.append(
                    (
                        fragment.position(),
                        fragment.length(),
                        fragment.text(),
                        QTextCharFormat(fragment.charFormat()),
                    )
                )
            it += 1
    return out


def _without_link(fmt: QTextCharFormat) -> QTextCharFormat:
    clean = QTextCharFormat(fmt)
    for prop in _LINK_PROPERTIES:
        clean.clearProperty(prop)
    return clean


def _neutralise(document: QTextDocument) -> None:
    """Turn links and images into plain text that names their destination. Back to front, so that positions
    found earlier stay valid while text is replaced."""
    fragments = _fragments(document)
    cursor = QTextCursor(document)
    following = ""  # the href of the fragment after this one, to print a destination once per link
    following_start = -1
    for position, length, text, fmt in reversed(fragments):
        href = fmt.anchorHref() if fmt.isAnchor() else ""
        ends_link = bool(href) and not (href == following and position + length == following_start)
        following, following_start = href, position
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        if fmt.isImageFormat():
            image = fmt.toImageFormat()
            alt = str(image.property(_Prop.ImageAltText) or "")
            words = f"[image: {alt}] ({image.name()})" if alt else f"[image] ({image.name()})"
            if href:
                words += f" ({href})"
            cursor.insertText(words * len(text), QTextCharFormat())
        elif href:
            clean = _without_link(fmt)
            cursor.setCharFormat(clean)
            label = "".join(t for _, _, t, f in fragments if f.isAnchor() and f.anchorHref() == href)
            if ends_link and label not in (href, href.removeprefix("mailto:"), href.removeprefix("http://")):
                cursor.setPosition(position + length)
                cursor.insertText(f" ({href})", QTextCharFormat())
        elif fmt.hasProperty(_Prop.TextToolTip):
            cursor.setCharFormat(_without_link(fmt))


def _is_code(block: QTextBlock) -> bool:
    fmt = block.blockFormat()
    return (
        fmt.hasProperty(_Prop.BlockCodeFence)
        or fmt.hasProperty(_Prop.BlockCodeLanguage)
        or fmt.nonBreakableLines()
    )


def _style(document: QTextDocument, base: QFont) -> list[tuple[int, int]]:
    """Apply the type scale. Returns the first and last block number of every code block, for painting."""
    t = theme.current()
    document.setDefaultFont(theme.font(base, theme.BODY_PX))
    document.setIndentWidth(22)
    runs: list[tuple[int, int]] = []
    blocks = _blocks(document)
    code = [_is_code(b) for b in blocks]
    cursor = QTextCursor(document)
    for i, block in enumerate(blocks):
        fmt = QTextBlockFormat(block.blockFormat())
        in_table = QTextCursor(block).currentTable() is not None
        last = i == len(blocks) - 1
        cursor.setPosition(block.position())
        cursor.setPosition(block.position() + max(0, block.length() - 1), QTextCursor.MoveMode.KeepAnchor)
        if code[i]:
            first_of_run = i == 0 or not code[i - 1]
            last_of_run = last or not code[i + 1]
            if first_of_run:
                runs.append((i, i))
            else:
                runs[-1] = (runs[-1][0], i)
            fmt.setNonBreakableLines(False)  # a long line wraps; it is never cut off at the right edge
            fmt.setLeftMargin(CODE_PAD + 2)
            fmt.setRightMargin(CODE_PAD + 2)
            fmt.setTopMargin(CODE_PAD if first_of_run else 0)
            fmt.setBottomMargin((CODE_PAD + (0 if last else PARAGRAPH_GAP)) if last_of_run else 0)
            chars = QTextCharFormat()
            chars.setFontFamilies(list(theme.MONO_FAMILIES))
            chars.setProperty(_Prop.FontPixelSize, theme.CODE_PX)
            chars.clearBackground()
            cursor.mergeCharFormat(chars)
        else:
            fmt.setTopMargin(0)
            if in_table or last:
                fmt.setBottomMargin(0)
            elif block.textList() is not None and block.next().textList() is not None:
                fmt.setBottomMargin(ITEM_GAP)
            else:
                fmt.setBottomMargin(PARAGRAPH_GAP)
            if fmt.headingLevel():
                fmt.setTopMargin(4 if i else 0)
                fmt.setBottomMargin(0 if last else 6)
            else:
                fmt.setLineHeight(
                    float(LINE_HEIGHT_PERCENT), QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
                )
        cursor.setPosition(block.position())
        cursor.setBlockFormat(fmt)
    for position, length, _text, fmt_chars in _fragments(document):
        block = document.findBlock(position)
        heading = block.blockFormat().headingLevel()
        if not heading and (not fmt_chars.fontFixedPitch() or _is_code(block)):
            continue
        new = QTextCharFormat(fmt_chars)
        if heading:
            new.clearProperty(_Prop.FontSizeAdjustment)
            new.setProperty(_Prop.FontPixelSize, theme.INPUT_PX)
            new.setFontWeight(QFont.Weight.DemiBold)
        else:  # inline code
            new.setFontFamilies(list(theme.MONO_FAMILIES))
            new.setProperty(_Prop.FontPixelSize, theme.CODE_PX)
            new.setBackground(QBrush(t.field))
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.setCharFormat(new)
    for frame in document.rootFrame().childFrames():
        if isinstance(frame, QTextTable):
            table = frame.format()
            table.setBorder(1)
            table.setBorderBrush(QBrush(t.border))
            table.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            table.setBorderCollapse(True)
            table.setCellPadding(6)
            table.setCellSpacing(0)
            frame.setFormat(table)
    return runs


class AnswerView(QTextEdit):
    """Read-only, scrollable, selectable. ``set_markdown`` is the only way text gets in."""

    def __init__(self, accessible_name: str) -> None:
        super().__init__()
        self._source = ""
        self._code_runs: list[tuple[int, int]] = []
        self.setObjectName("barAnswer")
        self.setAccessibleName(accessible_name)
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setAcceptDrops(False)
        self.setTabChangesFocus(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.render_markdown()

    @property
    def source(self) -> str:
        """The answer as it arrived, complete."""
        return self._source

    def set_markdown(self, text: str) -> None:
        self._source = text
        self.render_markdown()

    def render_markdown(self) -> None:
        """Build a fresh document from the source. Called again when the theme changes."""
        document = _InertDocument(self)
        document.setUndoRedoEnabled(False)
        document.setMarkdown(self._source, _FEATURES)
        _neutralise(document)
        self._code_runs = _style(document, self.font())
        document.setDocumentMargin(0)
        old = self.document()
        self.setDocument(document)
        if isinstance(old, _InertDocument):
            old.deleteLater()
        self.setAccessibleDescription(document.toPlainText())

    def sizeHint(self) -> QSize:
        return QSize(0, self.minimumHeight())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()  # the bar sets the height; Qt's default asks for 80 px whatever the text is

    def content_height(self, width: int) -> int:
        # Measured on a copy: a text width set on the live document would outlive the measurement and no
        # longer match the viewport once a scroll bar appears.
        probe = self.document().clone()
        probe.setTextWidth(width)
        height = math.ceil(probe.size().height())
        probe.deleteLater()
        return height

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # A press inside a selection would start a drag, which is another top-level window. Select afresh.
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._code_runs:
            document = self.document()
            layout = document.documentLayout()
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.current().field)
            for first, last in self._code_runs:
                top_block, bottom_block = document.findBlockByNumber(first), document.findBlockByNumber(last)
                layout.blockBoundingRect(bottom_block)  # makes sure both are laid out
                top = top_block.layout().position().y() + top_block.layout().boundingRect().top()
                bottom = bottom_block.layout().position().y() + bottom_block.layout().boundingRect().bottom()
                box = QRectF(0, top - CODE_PAD, self.viewport().width(), bottom - top + 2 * CODE_PAD)
                painter.drawRoundedRect(box, theme.BLOCK_RADIUS, theme.BLOCK_RADIUS)
            painter.end()
        super().paintEvent(event)
