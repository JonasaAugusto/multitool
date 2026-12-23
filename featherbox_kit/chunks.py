"""Divisão de texto longo em blocos, sem perder nenhum caractere (só biblioteca padrão)."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})([^\r\n]*)")
_SENTENCE = re.compile(r"(?<=[.!?…])[\"'”’)\]]{0,3}\s+")
_SPACE = re.compile(r"\s+")
_JOINER = "\u200d"


def split_text(text: str, limit: int) -> list[str]:
    """Divide em blocos de até ``limit`` caracteres; juntar os blocos refaz o texto exato.

    Cada corte usa a melhor divisa que couber: parágrafo, linha, frase, espaço e, sem nenhuma
    delas, o próprio limite. Um bloco de código Markdown que caiba no limite nunca é dividido.
    """
    if limit < 1:
        raise ValueError("O limite precisa ser de pelo menos 1 caractere.")
    levels = _boundaries(text, limit) if len(text) > limit else []
    chunks = []
    start = 0
    while len(text) - start > limit:
        cut = _best_cut(levels, start, start + limit) or _hard_cut(text, start, start + limit)
        chunks.append(text[start:cut])
        start = cut
    if start < len(text):
        chunks.append(text[start:])
    return chunks


def _best_cut(levels: list[list[int]], start: int, end: int) -> int | None:
    for cuts in levels:
        index = bisect_right(cuts, end)
        if index and cuts[index - 1] > start:
            return cuts[index - 1]
    return None


def _hard_cut(text: str, start: int, end: int) -> int:
    """Recua para não separar CRLF nem um emoji composto, se isso ainda deixar um bloco."""
    cut = end
    while cut > start and _glued(text[cut - 1], text[cut]):
        cut -= 1
    return cut if cut > start else end


def _glued(before: str, after: str) -> bool:
    return (
        before == _JOINER
        or after == _JOINER
        or (before == "\r" and after == "\n")
        or unicodedata.category(after) in ("Mn", "Me")  # acentos soltos e seletores de variação
        or "\U0001f3fb" <= after <= "\U0001f3ff"  # tons de pele
    )


def _boundaries(text: str, limit: int) -> list[list[int]]:
    """Posições de corte por nível, do melhor para o pior, fora dos blocos de código."""
    lines = [match.span() for match in _LINE.finditer(text)]
    blank = [text[start:end].isspace() for start, end in lines]
    paragraphs = [lines[i][0] for i in range(1, len(lines)) if blank[i - 1] and not blank[i]]
    blocks = [(a, b) for a, b in _code_blocks(text, lines) if b - a <= limit]
    starts = [a for a, _ in blocks]

    def allowed(cut: int) -> bool:
        index = bisect_right(starts, cut) - 1
        return index < 0 or cut == blocks[index][0] or cut >= blocks[index][1]

    levels = (
        paragraphs,
        [start for start, _ in lines],
        [match.end() for match in _SENTENCE.finditer(text)],
        [match.end() for match in _SPACE.finditer(text)],
    )
    return [[cut for cut in cuts if allowed(cut)] for cuts in levels]


def _code_blocks(text: str, lines: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Início e fim de cada bloco entre cercas; sem a cerca final, ele vai até o fim do texto."""
    opened, fence = -1, ""
    for start, end in lines:
        match = _FENCE.match(text, start, end)
        if not match:
            continue
        marks, rest = match.groups()
        if opened < 0:
            if marks[0] == "~" or "`" not in rest:  # ```assim``` é código dentro da linha
                opened, fence = start, marks
        elif marks.startswith(fence) and not rest.strip():
            yield opened, end
            opened = -1
    if opened >= 0:
        yield opened, len(text)
