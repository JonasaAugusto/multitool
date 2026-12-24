"""Confere se um trecho citado existe mesmo no texto original (só biblioteca padrão).

Limite: achar o trecho prova que ele está no texto, não que a IA o interpretou certo.

A busca é literal. Só se tolera o que a extração de texto e a digitação mudam sem mudar o sentido:
espaço e quebra de linha, hifenização, desenho das aspas e do travessão, forma Unicode do acento e
maiúsculas. Trecho quase igual não é prova. Para conferir a página, passe só o texto daquela página.
"""

from __future__ import annotations

import re
import unicodedata
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

MIN_CHARS = 12  # letras e números; menos que isso aparece em qualquer texto

_CHARS = {
    **dict.fromkeys("“”„‟«»", '"'),
    **dict.fromkeys("‘’‚‛`´", "'"),
    **dict.fromkeys("–—―‒−‐‑", "-"),
    # O pypdfium2 marca a hifenização com U+FFFE ou U+0002; U+00AD é o hífen opcional.
    **dict.fromkeys("\ufffe\x02\u00ad", "-"),
    **dict.fromkeys("\u200b\u200c\u200d\u2060\ufeff", ""),  # invisíveis
    "…": "...",
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
}
_HYPHENS = frozenset("-‐‑\ufffe\x02\u00ad")  # os que cortam palavra; o travessão fica de fora
_NUMBER_JOINTS = frozenset(".,/:-")
_EDGES = " \"'"
# Deixar de fora a negação que vem logo antes inverte o sentido do trecho.
_NEGATIONS = frozenset(
    unicodedata.normalize("NFD", word)
    for word in ("não", "nem", "nunca", "jamais", "tampouco", "sem", "not", "never")
)
_LONGEST_NEGATION = max(map(len, _NEGATIONS))
# Data (10/02/2025), hora (14:30 ou 14h30) ou número com separadores (1.250,90).
_NUMBER = re.compile(r"\d+(?:/\d+)+|\d+(?:[:h]\d+)+|\d+(?:[.,]\d+)*", re.IGNORECASE)
_THOUSANDS = re.compile(r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*")


@dataclass(frozen=True)
class Match:
    """Posições e texto do original, como está lá."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class _Normalized:
    text: str
    origin: array  # de que posição do original veio cada caractere


def find_quote(source: str, quote: str, *, near: int = 0) -> Match | None:
    """A ocorrência de ``quote`` mais perto da posição ``near``, ou None se ela não existir.

    Também é None se o trecho for curto demais, cortar uma palavra ou um número no meio, ou deixar
    de fora a negação que vem logo antes. Negação mais distante não é percebida.
    """
    best = None
    for match in _matches(source, quote):
        if best is not None and abs(match[0] - near) >= abs(best[0] - near):
            break  # as posições só crescem: daqui em diante fica mais longe
        best = match
    return None if best is None else Match(*best, source[best[0] : best[1]])


def count_quote(source: str, quote: str) -> int:
    """Quantas vezes o trecho aparece, sem contar ocorrências sobrepostas."""
    count = last_end = 0
    for start, end in _matches(source, quote):
        if start >= last_end:
            count, last_end = count + 1, end
    return count


def unsupported_numbers(statement: str, evidence: str) -> tuple[str, ...]:
    """Números de ``statement`` que não estão em ``evidence``, como foram escritos e sem repetir.

    Compara o valor: 1.250,90 e 1250,90 são o mesmo número. Data sem o ano é aceita se a prova tiver
    a data completa. Não confere sinal, unidade nem número por extenso.
    """
    known: set[tuple[str, ...]] = set()
    for match in _NUMBER.finditer(evidence):
        value = _number_value(match[0])
        known.add(value)
        if value[0] == "/":
            known.add(value[:3])
    missing = (m[0] for m in _NUMBER.finditer(statement) if _number_value(m[0]) not in known)
    return tuple(dict.fromkeys(missing))


def _number_value(written: str) -> tuple[str, ...]:
    """O que o número vale, em partes comparáveis. Sem int(): ele recusa número gigante."""
    if not written.isascii():
        written = "".join(str(int(c)) if c.isdecimal() else c for c in written)
    written = written.lower().replace("h", ":")
    for mark in "/:":
        if mark in written:
            return (mark, *(_plain(part) for part in written.split(mark)))
    whole, decimals = written, ""
    marks = [char for char in written if char in ".,"]
    if len(set(marks)) == 2 and marks.count(marks[-1]) == 1:  # 1.250,90 ou 1,250.90
        whole, decimals = written.rsplit(marks[-1], 1)
    elif marks == [","] or marks == ["."] and not _THOUSANDS.fullmatch(written):
        whole, decimals = written.split(marks[0])
    if any(mark in whole for mark in ".,"):
        if not _THOUSANDS.fullmatch(whole):
            return ("texto", written)  # versão, código ou item: 1.2.3
        whole = whole.replace(".", "").replace(",", "")
    return ("número", _plain(whole), decimals.rstrip("0"))


def _plain(digits: str) -> str:
    return digits.lstrip("0") or "0"


def _matches(source: str, quote: str) -> Iterator[tuple[int, int]]:
    wanted = _strip_edges(_normalize(quote).text)
    if sum(map(str.isalnum, wanted)) < MIN_CHARS:
        return
    normalized = _normalize_source(source)
    text, origin = normalized.text, normalized.origin
    for start in _occurrences(text, wanted):
        end = start + len(wanted)
        if _is_whole(text, origin, start, end):
            yield origin[start], origin[end - 1] + 1


def _strip_edges(text: str) -> str:
    """Tira as aspas e as reticências que a IA põe em volta da citação."""
    text = text.strip(_EDGES)
    while text.startswith("..."):
        text = text[3:].lstrip(_EDGES)
    while text.endswith("..."):
        text = text[:-3].rstrip(_EDGES)
    return text


@lru_cache(maxsize=1)  # várias citações costumam ser conferidas no mesmo texto
def _normalize_source(source: str) -> _Normalized:
    return _normalize(source)


def _normalize(source: str) -> _Normalized:
    chars: list[str] = []
    origin = array("q")
    size = len(source)
    index = 0
    while index < size:
        char = source[index]
        position = index
        index += 1
        if char.isspace():
            if chars and chars[-1] == " ":
                continue
            char = " "
        elif char in _HYPHENS:
            # Entre letras o hífen sai: "escri-/to" e "segunda-/feira" casam com o texto corrido.
            after = index
            while after < size and source[after].isspace():
                after += 1
            broken = any(c in "\r\n" for c in source[index:after])
            joins = after < size and source[after].isalpha() and (after == index or broken)
            if joins and chars and _is_letter(chars[-1]):
                index = after
                continue
            char = "-"
        elif not char.isascii():
            char = _CHARS.get(char, char)
            char = unicodedata.normalize("NFD", char).casefold()
        else:
            char = _CHARS.get(char, char).lower()
        for piece in char:
            chars.append(piece)
            origin.append(position)
    return _Normalized("".join(chars), origin)


def _occurrences(text: str, wanted: str) -> Iterator[int]:
    """Todas as posições, inclusive sobrepostas, em tempo linear (Knuth-Morris-Pratt)."""
    first = text.find(wanted)
    if first < 0:
        return
    size = len(wanted)
    fallback = array("q", [0]) * size
    matched = 0
    for index in range(1, size):
        while matched and wanted[index] != wanted[matched]:
            matched = fallback[matched - 1]
        if wanted[index] == wanted[matched]:
            matched += 1
        fallback[index] = matched
    matched = 0
    for index in range(first, len(text)):
        char = text[index]
        while matched and char != wanted[matched]:
            matched = fallback[matched - 1]
        if char == wanted[matched]:
            matched += 1
        if matched == size:
            yield index - size + 1
            matched = fallback[matched - 1]


def _is_letter(char: str) -> bool:
    return char.isalpha() or _is_mark(char)


def _is_mark(char: str) -> bool:
    return unicodedata.combining(char) != 0


def _is_word(char: str) -> bool:
    return char.isalnum() or char == "_" or _is_mark(char)


def _is_whole(text: str, origin: array, start: int, end: int) -> bool:
    """O trecho não começa nem termina no meio de uma palavra, de um número ou de um valor."""
    first, last = text[start], text[end - 1]
    if start:
        before = text[start - 1]
        far = text[start - 2] if start > 1 else ""
        if origin[start - 1] == origin[start] or _is_word(before) and _is_word(first):
            return False
        if first in "$%" and _is_word(before):  # "US$" sem o "US"
            return False
        if first.isdigit() and before in _NUMBER_JOINTS:
            # "1.500" sem o "1." e "-500" sem o sinal
            if far.isdigit() or before == "-" and not _is_word(far):
                return False
        if first in _NUMBER_JOINTS and before.isdigit() and text[start + 1 : start + 2].isdigit():
            return False
        if first.isdigit() and before == " " and far.isdigit():
            if _digits_after(text, start) == 3 and _digits_before(text, start - 1) <= 3:
                return False  # "1 500" sem o "1"
        if _negated(text, start):
            return False
    if end < len(text):
        after = text[end]
        if origin[end] == origin[end - 1] or _is_mark(after):
            return False
        if _is_word(last) and _is_word(after):
            return False
        if last.isdigit():
            if after in _NUMBER_JOINTS and text[end + 1 : end + 2].isdigit():
                return False
            if text[end : end + 2].lstrip(" ")[:1] in ("%", "‰"):
                return False
            if after == " " and _digits_after(text, end + 1) == 3:
                if _digits_before(text, end) <= 3:
                    return False
        if last in _NUMBER_JOINTS and after.isdigit() and text[end - 2].isdigit():
            return False
    return True


def _digits_after(text: str, start: int) -> int:
    """Quantos algarismos seguidos há a partir de start (conta até 4)."""
    piece = text[start : start + 4]
    return next((i for i, char in enumerate(piece) if not char.isdigit()), len(piece))


def _digits_before(text: str, end: int) -> int:
    piece = text[max(0, end - 4) : end][::-1]
    return next((i for i, char in enumerate(piece) if not char.isdigit()), len(piece))


def _negated(text: str, start: int) -> bool:
    before = text[max(0, start - _LONGEST_NEGATION - 3) : start].rstrip(_EDGES)
    size = len(before)
    while size and _is_word(before[size - 1]):
        size -= 1
    return before[size:] in _NEGATIONS
