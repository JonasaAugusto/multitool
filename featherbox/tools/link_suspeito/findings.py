"""O que a análise devolve: indícios explicados e texto hostil em forma que dá para mostrar."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace

MAX_MARKS = 2  # acentos seguidos sobre a mesma letra; além disso, o texto invade as linhas vizinhas

# Ocupam lugar ou somem na tela sem ser da categoria "controle" nem espaço do Unicode.
_BLANK = frozenset("\u115f\u1160\u2800\u3164\uffa0\u034f\u180b\u180c\u180d")
_BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_WEB = re.compile(r"\bhttp(s?):(?=[/\\])", re.IGNORECASE)


class InputError(ValueError):
    """Entrada que não dá para analisar. A mensagem está pronta para o usuário."""


@dataclass(frozen=True)
class Finding:
    """Um indício. ``level``: 1 leve, 2 médio, 3 grave."""

    code: str
    level: int
    title: str
    explanation: str
    evidence: str = ""


def _hidden(char: str) -> bool:
    if char == " ":
        return False
    return (
        char in _BLANK
        or unicodedata.category(char)[0] == "C"
        or unicodedata.category(char) in ("Zl", "Zp", "Zs")
        or "\ufe00" <= char <= "\ufe0f"
        or "\U000e0100" <= char <= "\U000e01ef"
    )


def has_hidden(text: str) -> bool:
    return any(not char.isascii() and _hidden(char) for char in text)


def has_bidi(text: str) -> bool:
    """Diz se há controles de direção, que fazem o texto aparecer em outra ordem."""
    return _BIDI.search(text) is not None


def drop_hidden(text: str) -> str:
    """Texto sem os caracteres que não aparecem, para comparar com o que a pessoa vê."""
    if text.isascii():
        return text
    return "".join(char for char in text if char in "\n\r\t" or not _hidden(char))


def visible(text: str, limit: int = 200) -> str:
    """Texto puro para mostrar: o que não aparece ou muda a leitura vira ``[U+202E]``.

    O resultado tem no máximo ``limit`` caracteres, contando as reticências do corte.
    """
    pieces: list[str] = []
    size = marks = 0
    for char in text:
        marks = marks + 1 if unicodedata.category(char) in ("Mn", "Me") else 0
        piece = f"[U+{ord(char):04X}]" if _hidden(char) or marks > MAX_MARKS else char
        pieces.append(piece)
        size += len(piece)
        if size > limit:
            break
    else:
        return "".join(pieces)
    while pieces and size > limit - 1:
        size -= len(pieces.pop())
    return "".join(pieces) + "…"


def unlink(text: str) -> str:
    """Troca http por hxxp, para o terminal ou o editor não transformar o endereço em link."""
    return _WEB.sub(r"hxxp\1:", text)


def merge(found: Iterable[Finding]) -> tuple[Finding, ...]:
    """Um indício de cada tipo, do mais grave ao mais leve.

    Trinta links com o mesmo problema são um indício só: o grau não sobe por repetição.
    """
    kept: dict[str, Finding] = {}
    repeated: dict[str, set[str]] = {}
    for item in found:
        repeated.setdefault(item.code, set()).add(item.evidence)
        if item.code not in kept or item.level > kept[item.code].level:
            kept[item.code] = item
    result = []
    for code, item in kept.items():
        others = len(repeated[code]) - 1
        if others:
            plural = "ocorrência" if others == 1 else "ocorrências"
            item = replace(item, evidence=f"{item.evidence} (e mais {others} {plural})")
        result.append(item)
    return tuple(sorted(result, key=lambda item: -item.level))
