"""Mostra o resumo e as respostas, com a página citada em cada ponto.

O texto da IA e do documento entra sempre como texto puro. Os únicos links são os que esta tela
cria, e eles só abrem a página do PDF já lido.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from PySide6.QtCore import QEvent, QUrl, Signal
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextBrowser

from featherbox_kit.qt import theme

from .digest import Digest
from .logic import SECTIONS
from .merge import Merged
from .proof import Citation, Point
from .questions import Answer
from .report import citation_text

UNPROVEN = "Sem prova: "
_LEVELS = {"title": (1, 5.0), "part": (2, 3.0), "section": (3, 1.0)}  # nível e aumento da letra
_Line = tuple[str, str, Citation | None]  # estilo, texto e, no trecho conferido, a citação


class ResultView(QTextBrowser):
    opened = Signal(object)  # a Citation cuja página foi pedida

    def __init__(self, name: str, placeholder: str) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setUndoRedoEnabled(False)
        self.setAccessibleName(name)
        self.setPlaceholderText(placeholder)
        self.setMinimumHeight(320)
        self.anchorClicked.connect(self._open)
        self._lines: list[_Line] = []
        self._links: list[Citation] = []

    def show_digest(self, digest: Digest, merged: Merged | None = None) -> None:
        titles = [merged.title if merged else "", *(part.title for part in digest.parts)]
        lines: list[_Line] = [("title", next(filter(None, titles), "Resumo"), None)]
        lines += _notes(digest.warnings)
        if merged:
            lines += [("part", "Resumo único", None), *_notes(merged.warnings)]
            lines += [("body", merged.summary, None), *_points(merged.points, digest.paged)]
        for part in digest.parts:
            lines += [("part", part.label[:1].upper() + part.label[1:], None)]
            lines += _notes(part.warnings)
            lines += [("body", part.summary, None), *_points(part.points, digest.paged)]
        self._show(lines)

    def show_answer(self, question: str, answer: Answer, paged: bool) -> None:
        lines: list[_Line] = [("part", question, None), ("body", answer.message, None)]
        lines += _notes(answer.warnings)
        for point in answer.points:
            lines += _point(point, paged)
        self._show(lines)

    def clear(self) -> None:
        self._lines, self._links = [], []
        super().clear()

    # -- desenho ------------------------------------------------------------------------
    def _show(self, lines: list[_Line]) -> None:
        self._lines = lines
        self._draw()

    def _draw(self) -> None:
        super().clear()
        self._links = []
        colors = theme.current()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for index, (style, text, citation) in enumerate(self._lines):
            if not text:
                continue
            block, plain = QTextBlockFormat(), QTextCharFormat()
            if style in _LEVELS:
                level, bigger = _LEVELS[style]
                block.setHeadingLevel(level)
                block.setTopMargin(14 if index else 0)
                plain.setFontPointSize(max(self.font().pointSizeF(), 9.0) + bigger)
                plain.setFontWeight(600)
            else:
                block.setTopMargin(6)
                block.setLeftMargin({"cite": 24, "point note": 24}.get(style, 0))
            if "note" in style or style == "unproven":
                strong = QTextCharFormat(plain)
                strong.setForeground(QColor(colors.warn))
                if style == "unproven":
                    strong.setFontWeight(600)
            else:
                strong = plain
            if index:
                cursor.insertBlock(block, plain)
            else:
                cursor.setBlockFormat(block)
            if style == "unproven":
                cursor.insertText(UNPROVEN, strong)
                cursor.insertText(text, plain)
            elif citation is not None:
                link = QTextCharFormat(plain)
                link.setAnchor(True)
                link.setAnchorHref(f"citacao:{len(self._links)}")
                link.setForeground(QColor(colors.accent))
                link.setFontUnderline(True)
                self._links.append(citation)
                cursor.insertText(citation.place, link)
                cursor.insertText(text.removeprefix(citation.place), plain)
            else:
                cursor.insertText(text, strong)
        cursor.endEditBlock()
        self.moveCursor(QTextCursor.MoveOperation.Start)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and self._lines:
            place = self.verticalScrollBar().value()
            self._draw()
            self.verticalScrollBar().setValue(place)

    def _open(self, url: QUrl) -> None:
        number = url.path()
        if url.scheme() == "citacao" and number.isdecimal() and int(number) < len(self._links):
            self.opened.emit(self._links[int(number)])


def _notes(warnings: Iterable[str], style: str = "note") -> list[_Line]:
    return [(style, f"Aviso: {text}", None) for text in warnings]


def _points(points: Iterable[Point], paged: bool) -> list[_Line]:
    points = tuple(points)
    lines: list[_Line] = []
    for kind, title in SECTIONS:
        if chosen := [point for point in points if point.kind == kind]:
            lines.append(("section", title, None))
            for point in chosen:
                lines += _point(point, paged)
    return lines


def _point(point: Point, paged: bool) -> list[_Line]:
    lines: list[_Line] = [("body" if point.proven else "unproven", _mark(point), None)]
    for item in point.citations:
        link: Any = item if item.ok and paged else None
        style = "cite" if item.ok else "point note"
        text = citation_text(item)
        lines.append((style, text if item.ok else text[:1].upper() + text[1:], link))
    return lines + _notes(point.warnings, "point note")


def _mark(point: Point) -> str:
    return f"• {point.text}" if point.proven else point.text
