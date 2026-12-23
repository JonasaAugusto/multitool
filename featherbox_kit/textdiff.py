"""Diferenças entre dois textos, para aceitar ou rejeitar uma a uma (só biblioteca padrão)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

# Números com separadores ficam inteiros: "1.250,00" muda de uma vez, não dígito a dígito.
_WORD = re.compile(r"\d+(?:[.,]\d+)*|[\w\u0300-\u036f]+|\s+|[^\w\s]")
_MAX_WORDS = 10_000  # trechos maiores são comparados só por linha


@dataclass(frozen=True)
class Edit:
    """Troca de ``before`` por ``after``; ``start`` e ``end`` são posições no texto antigo."""

    kind: Literal["insert", "delete", "replace"]
    before: str
    after: str
    start: int
    end: int


def diff(before: str, after: str) -> list[Edit]:
    """Compara por linha e, dentro das linhas alteradas, por palavra. A ordem é a do texto."""
    edits = []
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    for lines in _compare(old, new, 0):
        old_words, new_words = _WORD.findall(lines.before), _WORD.findall(lines.after)
        if lines.kind == "replace" and max(len(old_words), len(new_words)) <= _MAX_WORDS:
            edits += _compare(old_words, new_words, lines.start)
        else:
            edits.append(lines)
    return edits


def apply(before: str, edits: Iterable[Edit]) -> str:
    """Refaz o texto só com as mudanças aceitas, que precisam vir de ``diff(before, ...)``."""
    out = []
    position = 0
    for edit in sorted(edits, key=lambda e: (e.start, e.end)):
        if edit.start < position or before[edit.start : edit.end] != edit.before:
            raise ValueError("As mudanças não correspondem a este texto.")
        out += (before[position : edit.start], edit.after)
        position = edit.end
    return "".join((*out, before[position:]))


def _compare(old: Sequence[str], new: Sequence[str], offset: int) -> Iterator[Edit]:
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new).get_opcodes():
        removed = "".join(old[i1:i2])
        if tag != "equal":
            yield Edit(tag, removed, "".join(new[j1:j2]), offset, offset + len(removed))
        offset += len(removed)
