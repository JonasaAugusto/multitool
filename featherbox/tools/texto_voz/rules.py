"""Aplica regras de leitura ao texto numa passada só, sem reler o que já foi trocado."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    """Uma troca. start e end são posições no texto original."""

    start: int
    end: int
    before: str
    after: str
    kind: str


@dataclass(frozen=True)
class Rule:
    """Um padrão e a função que o converte. None quer dizer "não é comigo"."""

    kind: str
    pattern: re.Pattern[str]
    convert: Callable[[re.Match[str]], str | None]


def scan(text: str, rules: Sequence[Rule]) -> list[Change]:
    """Acha as trocas, em ordem e sem sobreposição.

    Em cada posição vale a primeira regra da lista que casar e devolver texto. Cada regra guarda
    a próxima posição em que casa, para não tentar todas as regras em todas as posições.
    """
    changes: list[Change] = []
    upcoming = [rule.pattern.search(text) for rule in rules]
    position = 0
    while True:
        chosen = -1
        for index, match in enumerate(upcoming):
            if match is not None and match.start() < position:
                match = upcoming[index] = rules[index].pattern.search(text, position)
            if match is None:
                continue
            best = upcoming[chosen] if chosen >= 0 else None
            if best is None or match.start() < best.start():
                chosen = index
        match = upcoming[chosen] if chosen >= 0 else None
        if match is None:
            return changes
        start, end = match.span()
        after = rules[chosen].convert(match) if end > start else None
        if after is None:
            upcoming[chosen] = (
                rules[chosen].pattern.search(text, start + 1) if start < len(text) else None
            )
            continue
        if after != match.group():
            changes.append(Change(start, end, match.group(), after, rules[chosen].kind))
        position = end


def apply(text: str, changes: Iterable[Change]) -> str:
    """Devolve o texto com as trocas. Troca que não corresponde ao texto levanta ValueError."""
    parts: list[str] = []
    position = 0
    for change in changes:
        if change.start < position or text[change.start : change.end] != change.before:
            raise ValueError("as trocas não correspondem a este texto")
        parts += (text[position : change.start], change.after)
        position = change.end
    return "".join((*parts, text[position:]))
