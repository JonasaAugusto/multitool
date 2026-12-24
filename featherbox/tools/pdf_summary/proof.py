"""Confere no documento cada citação que a IA devolve, sem Qt.

Achar o trecho prova que ele está na página, não que a IA o interpretou certo.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any

from featherbox_kit.outgoing import Outgoing
from featherbox_kit.prompts import as_text
from featherbox_kit.quotes import MIN_CHARS, find_quote, unsupported_numbers

from .blocks import Frame
from .pages import Document

MAX_CITATIONS = 5  # por ponto
NO_PROOF = "sem trecho que comprove"
_ODD_MARK = "dado_estranho"
_MARKER = re.compile(r"\[\[[A-Z][A-Z0-9_]*-[^\[\]\s]*\]\]")


@dataclass(frozen=True)
class Citation:
    page: int  # 0 se a IA não disse; em HTML e texto, o número da parte
    quote: str  # se ok, exatamente como está no documento
    ok: bool
    note: str = ""
    place: str = ""  # "página 12" ou "parte 3"


@dataclass(frozen=True)
class Point:
    text: str
    citations: tuple[Citation, ...]
    proven: bool
    warnings: tuple[str, ...] = ()
    kind: str = ""


def number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def ranges(numbers: Iterable[int]) -> str:
    """1, 2, 3 e 7 viram "1 a 3, 7"."""
    groups: list[list[int]] = []
    for value in sorted(set(numbers)):
        if groups and value == groups[-1][1] + 1:
            groups[-1][1] = value
        else:
            groups.append([value, value])
    return ", ".join(number(a) if a == b else f"{number(a)} a {number(b)}" for a, b in groups)


def place(paged: bool, numbers: Collection[int]) -> str:
    """ "página 3", "páginas 3 a 5" ou, sem páginas, "parte 3"."""
    word = "página" if paged else "parte"
    return f"{word}{'s' if len(set(numbers)) > 1 else ''} {ranges(numbers)}"


def reading_warnings(document: Document) -> tuple[str, ...]:
    """O que não foi lido ou foi lido com dúvida; ``document`` já em ``sections``."""
    notes = list(document.warnings)
    if recognized := [p.number for p in document.pages if p.origin == "ocr"]:
        notes.append(
            f"Texto reconhecido de imagem, que pode ter erro: {place(document.paged, recognized)}."
        )
    empty = [p for p in document.pages if p.origin == "vazia" and not p.scanned]
    if blank := [page.number for page in empty]:
        notes.append(f"Sem texto: {place(document.paged, blank)}.")
    return tuple(notes)


def read_points(raw: Any, outgoing: Outgoing, frame: Frame) -> list[dict[str, Any]]:
    """Os pontos da resposta com os dados ocultos de volta, ainda sem conferência."""
    points = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            points.append({})  # conta como ilegível
            continue
        item = strip_marks(item, frame)
        text = as_text(item.get("texto"))
        quotes = " ".join(as_text(c.get("trecho")) for c in _citations(item))
        # Dado oculto trocado ou alterado não aparece mais depois que os valores voltam.
        used = set(_MARKER.findall(text))
        odd = used - set(_MARKER.findall(quotes)) if quotes else set()
        odd |= {mark for mark in used if mark not in outgoing.text}
        points.append({**outgoing.restore_data(item), _ODD_MARK: bool(odd)})
    return points


def strip_marks(data: Any, frame: Frame) -> Any:
    if isinstance(data, str):
        return frame.strip(data)
    if isinstance(data, list):
        return [strip_marks(item, frame) for item in data]
    if isinstance(data, dict):
        return {str(key): strip_marks(value, frame) for key, value in data.items()}
    return data


def _citations(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("citacoes")
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def check_point(item: Any, document: Document, sent: Collection[int]) -> Point | None:
    """Confere o ponto nas páginas enviadas. None se não houver texto a mostrar."""
    text = " ".join(as_text(item.get("texto")).split()) if isinstance(item, dict) else ""
    if not text:
        return None
    raw = _citations(item)
    citations = tuple(check_citation(c, document, sent) for c in raw[:MAX_CITATIONS])
    good = [citation for citation in citations if citation.ok]
    notes = [] if good else [NO_PROOF]
    if good:
        numbers = unsupported_numbers(text, "\n".join(citation.quote for citation in good))
        where = "no trecho"
    else:
        numbers = unsupported_numbers(text, text_of(document, sent))
        where = "nas páginas enviadas" if document.paged else "no texto enviado"
    if numbers:
        notes.append(f"número que não está {where}: {', '.join(numbers)}")
    if item.get(_ODD_MARK):
        notes.append("a IA citou um dado oculto que não está no trecho")
    if len(raw) > MAX_CITATIONS:
        notes.append(f"citações a mais, não conferidas: {len(raw) - MAX_CITATIONS}")
    return Point(text, citations, bool(good), tuple(notes), as_text(item.get("tipo")))


def text_of(document: Document, numbers: Collection[int]) -> str:
    return "\n".join(page.text for page in document.pages if page.number in numbers)


def check_citation(raw: dict[str, Any], document: Document, sent: Collection[int]) -> Citation:
    """Procura o trecho na página citada e, se não estiver nela, nas outras enviadas."""
    claimed = _page_number(raw.get("pagina", raw.get("parte")))
    quote = " ".join(as_text(raw.get("trecho")).split())
    pages = {page.number: page for page in document.pages if page.number in sent}

    def refused(note: str) -> Citation:
        where = place(document.paged, [claimed]) if claimed else ""
        return Citation(claimed, quote, False, note, where)

    if sum(map(str.isalnum, quote)) < MIN_CHARS:
        return refused("trecho curto demais para conferir" if quote else "sem trecho")
    note = ""
    page = pages.get(claimed)
    match = find_quote(page.text, quote) if page else None
    if match is None:
        found = [
            (other, hit)
            for other in pages.values()
            if other is not page and (hit := find_quote(other.text, quote))
        ]
        if len(found) > 1:
            return refused(
                f"não está onde a IA disse e aparece em mais de um lugar: "
                f"{place(document.paged, [other.number for other, _ in found])}"
            )
        if not found:
            if page is None and claimed:
                return refused(f"{place(document.paged, [claimed])} não foi enviada à IA")
            return refused("trecho não encontrado")
        ((page, match),) = found
        said = place(document.paged, [claimed]) if claimed else "nenhum lugar"
        note = f"a IA citou {said}; o trecho está na {place(document.paged, [page.number])}"
    if page.origin == "ocr":
        ocr = "conferido com o texto reconhecido da imagem, que pode ter erro"
        note = f"{note}; {ocr}" if note else ocr
    return Citation(page.number, match.text, True, note, place(document.paged, [page.number]))


def _page_number(value: Any) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value.strip()):
        value = int(value)
    return value if type(value) is int and 0 < value < 10**6 else 0
