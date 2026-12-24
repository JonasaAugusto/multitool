"""Confere cada item da ata contra a transcrição (só biblioteca padrão).

Achar o trecho prova que aquilo foi dito, não que virou decisão: "vamos pensar em contratar" pode
voltar como "decidido contratar", com trecho verdadeiro. Por isso o trecho vai sempre com o item, e
o que parece dúvida, negação ou acréscimo da IA vira aviso. Nada aqui confia na resposta da IA.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from featherbox_kit.prompts import as_text, as_texts
from featherbox_kit.quotes import Match, count_quote, find_quote, unsupported_numbers

from .transcript import NO_SPEAKER, Transcript, _is_name, _prefix, clock

DECISION, TASK, PENDING = KINDS = ("decisao", "tarefa", "pendencia")
UNCHECKED = "não conferido"
DOUBT = "confira: o trecho parece dúvida ou negação"

_NEARBY = 200  # até onde, em volta do trecho, o nome e o prazo podem estar na mesma fala
_OUTSIDE = 60  # quanto da fala anterior ou seguinte entra na busca por dúvida
_WORD = re.compile(r"[\w\u0300-\u036f]+")
_SENTENCE_END = re.compile(r"[.!?…]+(?=\s|$)")
_ECHO = re.compile(r"#\d{1,7} \[[^\[\]]{1,20}\](?: \(continuação\))? ?")  # numeração do pedido
_DOUBTS = re.compile(
    r"\?|\b(?:talvez|nao|nunca|jamais|nem|sera que|quem sabe|pode ser|acho que|depende|sei la"
    r"|se der|a definir|vamos (?:pensar|ver|avaliar|estudar))\b"
)
_FIRST_PERSON = re.compile(
    r"\beu\b(?! (?:acho|achei|acredito|creio|penso|pensei|queria|gostaria|sugiro|soube|ouvi|vi)\b)"
    r"|\b(?:comigo|pode deixar|deixa que eu|vou|faco|mando|envio|fico|cuido|assumo|preparo|resolvo"
    r"|marco|compro|ligo|levo|trago|escrevo|reviso|entrego)\b"
)
_NOBODY = frozenset(
    "nao identificado,nao informado,nao definido,nao mencionado,nao especificado,sem responsavel,"
    "sem prazo,indefinido,desconhecido,ninguem,nenhum,n a,na,null,none".split(",")
)
_PRONOUNS = frozenset(
    "eu ele ela eles elas nos voce voces tu a gente alguem o os as um uma quem todos todo mundo "
    "cada isso esse essa este esta de da do e".split()
)
_TIME_WORDS = frozenset(
    "hoje amanha ontem segunda terca quarta quinta sexta sabado domingo janeiro fevereiro marco "
    "abril maio junho julho agosto setembro outubro novembro dezembro semana mes ano".split()
)


@dataclass(frozen=True)
class Proof:
    """Onde está o trecho. Com ``ok``, ``full_text[start:end]`` é igual a ``quote``."""

    line: int  # primeira fala do trecho; sem prova, a que a IA indicou (0 se nenhuma)
    quote: str  # como está na transcrição; sem prova, o que a IA alegou
    ok: bool
    when: str  # "00:12:05", "sem horário" ou "não conferido"
    last_line: int = 0
    start: int = 0
    end: int = 0


@dataclass(frozen=True)
class ItemOfMinutes:
    kind: str  # decisao, tarefa ou pendencia
    text: str  # redação da IA
    proof: Proof
    owner: str = NO_SPEAKER
    due: str = ""  # como foi dito; nunca convertido em data
    warnings: tuple[str, ...] = ()

    @property
    def proven(self) -> bool:
        return self.proof.ok


class Source:
    """A transcrição como um texto só, com uma fala depois da outra, separadas por espaço."""

    def __init__(self, transcript: Transcript) -> None:
        self.transcript = transcript
        rows = [" ".join(line.text.split()) for line in transcript.lines]
        self.full_text = " ".join(rows)
        self._starts: list[int] = []
        position = 0
        for row in rows:
            self._starts.append(position)
            position += len(row) + 1
        self._ends = [start + len(row) for start, row in zip(self._starts, rows, strict=True)]

    def span(self, first: int, last: int) -> tuple[int, int]:
        """Posição das falas de número ``first`` a ``last``, que começam em 1."""
        return self._starts[first - 1], self._ends[last - 1]

    def line_at(self, position: int) -> int:
        return bisect_right(self._starts, position)

    def when(self, number: int) -> str:
        return clock(self.transcript.lines[number - 1].start)

    def speaker(self, number: int) -> str:
        """Pessoa da fala, só se marcada no arquivo ou confirmada por quem usa."""
        return self.transcript.lines[number - 1].speaker if self._confirmed else ""

    @property
    def _confirmed(self) -> bool:
        return self.transcript.speakers_confirmed


def check_item(raw: Any, source: Source, first: int, last: int) -> ItemOfMinutes | None:
    """Confere um item contra as falas ``first`` a ``last``; None se ele não diz nada."""
    if not isinstance(raw, dict):
        return None
    text, quote = _one_line(raw.get("texto")), _one_line(raw.get("trecho"))
    if not (text or quote):
        return None
    warnings: list[str] = []
    kind = fold(as_text(raw.get("tipo")))
    if kind not in KINDS:
        kind = PENDING
        warnings.append("a IA não disse se é decisão, tarefa ou pendência")
    owner, due = _one_line(raw.get("responsavel")), _one_line(raw.get("prazo"))
    owner = "" if _says_nothing(owner) else owner
    due = "" if _says_nothing(due) else due

    line = _line_number(raw.get("fala"))
    if not first <= line <= last:
        line = 0
    found, notes = _locate(quote, line, source, first, last)
    warnings += notes
    if found is None:
        if owner:
            warnings.append(f"responsável sugerido pela IA, sem prova: “{owner}”")
        if due:
            warnings.append(f"prazo sugerido pela IA, sem prova: “{due}”")
        proof = Proof(line, quote, False, UNCHECKED, line)
        return ItemOfMinutes(kind, text or quote, proof, warnings=tuple(warnings))

    begin, end = source.line_at(found.start), source.line_at(found.end - 1)
    proof = Proof(begin, found.text, True, source.when(begin), end, found.start, found.end)
    if end > begin:
        warnings.append(f"o trecho junta as falas {begin} a {end}")
    name, notes = _owner(owner, source, proof)
    warnings += notes
    said, notes = _due(due, source, proof)
    warnings += notes
    warnings += _meaning(text, source, proof)
    return ItemOfMinutes(kind, text or found.text, proof, name, said, tuple(warnings))


# -- trecho --------------------------------------------------------------------
def _locate(
    quote: str, line: int, source: Source, first: int, last: int
) -> tuple[Match | None, list[str]]:
    base, limit = source.span(first, last)
    text = source.full_text[base:limit]
    quote = _ECHO.sub("", quote)
    if not quote:
        return None, ["a IA não citou nenhum trecho"]
    match = _nearest(text, quote, line, source, base)
    if match is None and " | " in quote:  # repetiu também o nome que vai antes da fala
        quote = quote.partition(" | ")[2]
        match = _nearest(text, quote, line, source, base)
    if match is None:
        return None, ["o trecho citado não está na transcrição, ou é curto demais para conferir"]
    match = Match(match.start + base, match.end + base, match.text)
    begin, end = source.line_at(match.start), source.line_at(match.end - 1)
    if begin <= line <= end:
        return match, []
    if line and begin - 1 <= line <= end + 1:
        return match, [f"a IA indicou a fala {line}; o trecho está na fala {begin}"]
    if count_quote(text, quote) > 1:
        return None, ["o trecho aparece em mais de um ponto e a IA não indicou o certo"]
    told = f"indicou a fala {line}" if line else "não indicou a fala"
    return match, [f"a IA {told}; o trecho está na fala {begin}"]


def _nearest(text: str, quote: str, line: int, source: Source, base: int) -> Match | None:
    if not line:
        return find_quote(text, quote)
    start, end = (position - base for position in source.span(line, line))
    match = find_quote(text, quote, near=start)
    if match and not (match.start < end and match.end > start):
        other = find_quote(text, quote, near=end)
        if other and other.start < end and other.end > start:
            return other
    return match


# -- responsável e prazo -------------------------------------------------------
def _owner(claim: str, source: Source, proof: Proof) -> tuple[str, list[str]]:
    if not claim:
        return NO_SPEAKER, []
    whole = _person(claim, source, proof)
    if whole[0]:
        return whole
    names = [name for name in re.split(r"\s*[,;/&]\s*|\s+e\s+", claim) if name]
    if len(names) < 2:
        return NO_SPEAKER, [f"a IA sugeriu “{claim}” como responsável; as falas não comprovam"]
    proven, warnings = [], []
    for name in names:
        person, notes = _person(name, source, proof)
        warnings += notes
        if person:
            proven.append(person)
        else:
            warnings.append(f"a IA sugeriu “{name}” como responsável; as falas não comprovam")
    return ", ".join(dict.fromkeys(proven)) or NO_SPEAKER, warnings


def _person(claim: str, source: Source, proof: Proof) -> tuple[str, list[str]]:
    words = _words(claim)
    if not words:
        return "", []
    if not set(words) <= _PRONOUNS:
        for start, end in _bodies(source, proof, 0):
            if spot := _find_words(source.full_text, words, start, end):
                return source.full_text[slice(*spot)], []
    elif words != ["eu"]:
        return "", []
    for number in range(proof.line, proof.last_line + 1):
        speaker = source.speaker(number)
        if not speaker or words != ["eu"] and not _contains(_words(speaker), words):
            continue
        start, end = source.span(number, number)
        piece = source.full_text[max(start, proof.start) : min(end, proof.end)]
        if _FIRST_PERSON.search(fold(piece)):
            return speaker, []
    if words != ["eu"]:
        for start, end in _bodies(source, proof, _NEARBY):
            if spot := _find_words(source.full_text, words, start, end):
                note = "o nome do responsável está na fala, mas fora do trecho citado"
                return source.full_text[slice(*spot)], [note]
    return "", []


def _bodies(source: Source, proof: Proof, margin: int) -> Iterator[tuple[int, int]]:
    """Pedaços citados de cada fala, sem o "Ana: " do começo: ninguém confirmou que é a pessoa."""
    for number in range(proof.line, proof.last_line + 1):
        start, end = source.span(number, number)
        name, rest = _prefix(source.full_text[start:end])
        if rest and _is_name(name):
            start = end - len(rest)
        start, end = max(start, proof.start - margin), min(end, proof.end + margin)
        if start < end:
            yield start, end


def _due(claim: str, source: Source, proof: Proof) -> tuple[str, list[str]]:
    words = _words(claim)
    if not claim:
        return "", []
    if len("".join(words)) > 1 or claim.isdigit():
        first, last = source.span(proof.line, proof.last_line)
        text = source.full_text
        if spot := _find_words(text, words, proof.start, proof.end):
            return text[slice(*spot)], []
        start, end = max(first, proof.start - _NEARBY), min(last, proof.end + _NEARBY)
        if spot := _find_words(text, words, start, end):
            return text[slice(*spot)], ["o prazo está na fala, mas fora do trecho citado"]
    return "", [f"a IA sugeriu o prazo “{claim}”, que não foi dito assim nas falas citadas"]


# -- sentido -------------------------------------------------------------------
def _meaning(text: str, source: Source, proof: Proof) -> list[str]:
    warnings = []
    if numbers := unsupported_numbers(text, proof.quote):
        warnings.append(f"número que não está no trecho: {', '.join(numbers)}")
    known = {
        word
        for start, end in [(proof.start, proof.end)]
        for word in _words(source.full_text[start:end])
    }
    for number in range(proof.line, proof.last_line + 1):
        known.update(_words(source.speaker(number)))
    people = {word for name in source.transcript.speakers for word in _words(name)}
    added = []
    for match in _WORD.finditer(text):
        word = fold(match[0])
        opens = not text[: match.start()].rstrip(" \"'“(") or text[: match.start()].rstrip()[
            -1:
        ] in (".", "!", "?", ":")
        named = match[0][0].isupper() and (not opens or word in people)
        if word not in known and (named or word in _TIME_WORDS):
            added.append(match[0])
    if added:
        warnings.append(f"nome ou data que não está no trecho: {', '.join(dict.fromkeys(added))}")
    if _DOUBTS.search(fold(_sentence(source, proof))):
        warnings.append(DOUBT)
    return warnings


def _sentence(source: Source, proof: Proof) -> str:
    """O trecho com o resto da frase: "vamos contratar" pode vir de "não sei se vamos contratar"."""
    text = source.full_text
    first, last = source.span(proof.line, proof.last_line)
    start = max(0, first - _OUTSIDE, proof.start - _NEARBY)
    end = min(len(text), last + _OUTSIDE, proof.end + _NEARBY)
    for stop in _SENTENCE_END.finditer(text, start, proof.start):
        start = stop.end()
    if not _SENTENCE_END.search(text, max(proof.start, proof.end - 3), proof.end):
        if stop := _SENTENCE_END.search(text, proof.end, end):
            end = stop.end()
    else:
        end = proof.end
    return text[start:end]


# -- palavras ------------------------------------------------------------------
def fold(text: str) -> str:
    """Sem acento e sem maiúsculas, para comparar."""
    plain = unicodedata.normalize("NFD", text)
    return "".join(char for char in plain if not unicodedata.combining(char)).casefold().strip()


def _words(text: str) -> list[str]:
    return [fold(word) for word in _WORD.findall(text)]


def _contains(words: list[str], wanted: list[str]) -> bool:
    size = len(wanted)
    return any(words[i : i + size] == wanted for i in range(len(words) - size + 1))


def _find_words(text: str, wanted: list[str], start: int, end: int) -> tuple[int, int] | None:
    """As mesmas palavras inteiras, em sequência; "10" não vale por "10/12" nem por "2,10"."""
    if not wanted:
        return None
    tokens = [(match.start(), match.end()) for match in _WORD.finditer(text, start, end)]
    folded = [fold(text[a:b]) for a, b in tokens]
    size = len(wanted)
    for index in range(len(tokens) - size + 1):
        if folded[index : index + size] != wanted:
            continue
        a, b = tokens[index][0], tokens[index + size - 1][1]
        cut_before = re.search(r"\w[.,/:]$", text[max(0, a - 2) : a]) and text[a].isdigit()
        cut_after = re.match(r"[.,/:]\d", text[b : b + 2]) and text[b - 1].isdigit()
        if not (cut_before or cut_after):
            return a, b
    return None


def _says_nothing(text: str) -> bool:
    return " ".join(_words(text)) in _NOBODY or not _words(text)


def _one_line(value: Any) -> str:
    text = ", ".join(as_texts(value)) if isinstance(value, list) else as_text(value)
    return " ".join(text.split())


def _line_number(value: Any) -> int:
    if isinstance(value, str) and (match := re.fullmatch(r"\s*#?([0-9]{1,7})\s*", value)):
        return int(match[1])
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
