"""Escreve o resumo e as respostas em Markdown, com a origem de cada ponto (biblioteca padrão).

O texto vem do documento e da IA: não vira link, imagem, HTML nem título.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

from .logic import SECTIONS
from .pages import Document
from .proof import Citation, Point

if TYPE_CHECKING:
    from .digest import Digest
    from .merge import Merged
    from .questions import Answer


def to_markdown(digest: Digest, source: str, merged: Merged | None = None) -> str:
    """O resumo por partes; com ``merged``, o resumo único vem antes delas."""
    titles = [merged.title if merged else "", *(part.title for part in digest.parts)]
    lines = [f"# {plain(next(filter(None, titles), 'Resumo'))}", "", f"Fonte: {plain(source)}"]
    lines += _warnings(digest.warnings)
    if merged:
        lines += ["", "## Resumo único", *_warnings(merged.warnings), *_body(merged.summary)]
        lines += _points(merged.points)
    for part in digest.parts:
        lines += ["", f"## {part.label[:1].upper()}{part.label[1:]}", *_warnings(part.warnings)]
        lines += [*_body(part.summary), *_points(part.points)]
    return "\n".join(lines) + "\n"


def answer_markdown(question: str, answer: Answer, source: str) -> str:
    lines = [f"# {plain(question)}", "", f"Fonte: {plain(source)}", *_warnings(answer.warnings)]
    lines += ["", plain(answer.message)]
    if answer.points:
        lines += ["", *(line for point in answer.points for line in _point(point))]
    return "\n".join(lines) + "\n"


def numbered_text(document: Document) -> str:
    """O texto lido, sem IA. No PDF, cada página vem com o número e diz se veio do OCR."""
    if not document.paged:
        return f"{document.text}\n"
    notes = {"ocr": " (reconhecida por OCR)", "vazia": " (sem texto)", "falhou": " (não lida)"}
    parts = []
    for page in document.pages:
        note = notes.get(page.origin, "")
        if page.scanned and page.origin != "ocr":
            note = " (digitalizada, sem reconhecimento)"
        parts.append(f"--- Página {page.number}{note} ---\n{page.text}".rstrip())
    return "\n\n".join(parts) + "\n"


def plain(text: str) -> str:
    """Uma linha só, sem nada que um leitor de Markdown transforme em outra coisa."""
    text = re.sub(r"([\\`\[\]<])", r"\\\1", " ".join(text.split()))
    return f"\\{text}" if text[:1] and text[:1] in "#>+-*=~|" else text


def citation_text(citation: Citation) -> str:
    """ "página 3: “trecho”", com "não conferida" na frente quando o trecho não foi achado."""
    quote = f"“{citation.quote}”" if citation.quote else "sem trecho"
    text = f"{citation.place}: {quote}" if citation.place else quote
    if not citation.ok:
        text = f"não conferida, {text}"
    return f"{text} ({citation.note})" if citation.note else text


def _warnings(warnings: Iterable[str]) -> list[str]:
    lines = [f"- Aviso: {plain(text)}" for text in warnings]
    return ["", *lines] if lines else []


def _body(text: str) -> list[str]:
    paragraphs = [plain(line) for line in text.splitlines() if line.strip()]
    return [line for paragraph in paragraphs for line in ("", paragraph)]


def _points(points: Iterable[Point]) -> list[str]:
    points = tuple(points)
    lines = []
    for kind, title in SECTIONS:
        if chosen := [point for point in points if point.kind == kind]:
            lines += ["", f"### {title}", ""]
            lines += [line for point in chosen for line in _point(point)]
    return lines


def _point(point: Point) -> list[str]:
    lines = [f"- {plain(point.text)}"]
    lines += [f"  - {plain(citation_text(citation))}" for citation in point.citations]
    return lines + [f"  - Aviso: {plain(note)}" for note in point.warnings]
