"""O que na estrutura não está nas notas e o usuário precisa conferir (sem IA e sem Qt).

Limite: a comparação é de números, nomes e trechos. Uma frase errada feita só com números e nomes
que estão nas notas não é percebida.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from featherbox_kit import quotes

from .logic import Outline

_WORDS = {
    **dict(um=1, uma=1, dois=2, duas=2, tres=3, quatro=4, cinco=5, seis=6, sete=7, oito=8, nove=9),
    **dict(dez=10, onze=11, doze=12, treze=13, quatorze=14, catorze=14, quinze=15, dezesseis=16),
    **dict(dezessete=17, dezoito=18, dezenove=19, vinte=20, trinta=30, quarenta=40, cinquenta=50),
    **dict(sessenta=60, setenta=70, oitenta=80, noventa=90, cem=100, cento=100, duzentos=200),
    **dict(duzentas=200, trezentos=300, trezentas=300, quatrocentos=400, quatrocentas=400),
    **dict(quinhentos=500, quinhentas=500, seiscentos=600, seiscentas=600, setecentos=700),
    **dict(setecentas=700, oitocentos=800, oitocentas=800, novecentos=900, novecentas=900),
}
_SCALES = {
    "mil": 10**3,
    "k": 10**3,
    **dict.fromkeys(("mi", "milhao", "milhoes"), 10**6),
    **dict.fromkeys(("bi", "bilhao", "bilhoes"), 10**9),
}
_CURRENCIES = {
    "r$": "R$", "us$": "US$", "$": "US$", "€": "€", "£": "£",
    "real": "R$", "reais": "R$", "dolar": "US$", "dolares": "US$", "euro": "€", "euros": "€",
}  # fmt: skip
_WORD = "|".join(sorted({*_WORDS, "mil", "milhao", "milhoes", "bilhao", "bilhoes"}, key=len)[::-1])
# Aplicado ao texto sem acentos e em minúsculas, que tem o mesmo tamanho do original.
_NUMBER = re.compile(
    r"(?P<before>(?:r|us)?\$ ?|[€£] ?)?"
    r"(?:(?<![\w.,/])(?P<digits>\d+(?:/\d+)+|\d+(?:[:h]\d+)+|\d+(?:[.,]\d+)*)"
    r"(?: ?(?P<scale>mil|milhao|milhoes|bilhao|bilhoes|mi|bi|k)\b)?"
    rf"|\b(?P<words>(?:{_WORD})(?: (?:e )?(?:{_WORD}))*)\b)"
    r"(?P<after> ?%| por cento\b| (?:de )?(?:reais|real|dolares|dolar|euros|euro)\b)?"
    r"(?P<noun> (?:de )?[a-z]{2,}\b)?"
)
_LEAD_IN = re.compile(r"\bslides?(?: n[ºo.]*)? $")
_PLACEHOLDER = re.compile(r"(?<!\[)\[[^\[\]]{3,200}\](?!\])")
_TOKEN = re.compile(r"[^\W_]+(?:[-'’.&+#][^\W_]+)*[+#]*")
_LINKS = frozenset(("de", "da", "do", "das", "dos"))
_COMMON = frozenset(("ia", "mvp", "cta", "q&a", "faq"))


@dataclass(frozen=True)
class Review:
    """O que conferir antes de apresentar. Vazio não quer dizer que está tudo certo."""

    numbers: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()  # sem trecho das notas que os sustente
    gaps: tuple[str, ...] = ()  # "[informar ...]"

    @property
    def count(self) -> int:
        return len(self.numbers) + len(self.names) + len(self.topics) + len(self.gaps)

    def lines(self, limit: int | None = None) -> list[str]:
        """Um bloco por tipo; com ``limit``, diz quantos ficaram sem mostrar."""
        out = []
        for title, items in (
            ("Números que não estão nas notas", self.numbers),
            ("Nomes que não estão nas notas", self.names),
            ("Tópicos sem um trecho das notas que os sustente", self.topics),
            ("Lacunas para preencher", self.gaps),
        ):
            if items:
                out.append(f"{title} ({len(items)}):")
                out += [f"• {item}" for item in items[:limit]]
                if limit is not None and len(items) > limit:
                    out.append(f"• e mais {len(items) - limit}")
        return out


def review(outline: Outline, source: str, *, minutes: int = 0, unsourced=()) -> Review:
    """Confere a estrutura, editada ou não. ``unsourced`` vem da resposta da IA."""
    current = {topic for slide in outline.slides for topic in slide.topics}
    return Review(
        unsupported_numbers(outline, source, minutes=minutes),
        unsupported_names(outline, source),
        tuple(
            topic for topic in unsourced if topic in current and not _PLACEHOLDER.fullmatch(topic)
        ),
        tuple(dict.fromkeys(m[0] for text in _texts(outline) for m in _PLACEHOLDER.finditer(text))),
    )


def _texts(outline: Outline) -> Iterator[str]:
    yield from (outline.title, outline.hook)
    for slide in outline.slides:
        yield from (slide.title, slide.goal, *slide.topics)
    yield from outline.tips


def _composed(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, com uma posição para cada caractere do original."""
    out = []
    for char in text:
        base = unicodedata.normalize("NFD", char)[0].lower()
        out.append(" " if char.isspace() else base if len(base) == 1 else char)
    return "".join(out)


# -- números -------------------------------------------------------------------
@dataclass(frozen=True)
class _Number:
    value: str  # no formato que o kit compara
    unit: str  # "%", moeda ou ""
    text: str  # com a palavra seguinte, para achar no slide
    minutes: bool


def unsupported_numbers(outline: Outline, source: str, *, minutes: int = 0) -> tuple[str, ...]:
    """Números, também por extenso, que não estão nas notas com a mesma unidade.

    Ficam de fora o número do slide, a duração (``minutes``) e os minutos citados nas dicas.
    """
    known: dict[str, list[str]] = {}
    for number in _numbers(source):
        known.setdefault(number.unit, []).append(number.value)
    tips = set(outline.tips)
    used = [
        number
        for text in _texts(outline)
        for number in _numbers(_PLACEHOLDER.sub(" ", text))
        if not (number.minutes and (text in tips or number.value == str(minutes)))
    ]
    missing = set()
    for unit in {number.unit for number in used}:
        values = "\n".join(number.value for number in used if number.unit == unit)
        evidence = "\n".join(known.get(unit, ()))
        missing |= {(unit, value) for value in quotes.unsupported_numbers(values, evidence)}
    return tuple(dict.fromkeys(n.text for n in used if (n.unit, n.value) in missing))


def _numbers(text: str) -> Iterator[_Number]:
    text = _composed(text)
    folded = _fold(text)
    for match in _NUMBER.finditer(folded):
        if match["words"]:
            total = _spelled(match["words"])
            if total == 1:  # "um" quase sempre é artigo
                continue
            value = str(total)
        elif _LEAD_IN.search(folded, max(0, match.start() - 12), match.start()):
            continue
        else:
            value = match["digits"]
            if scale := _SCALES.get(match["scale"] or ""):
                value = _scaled(value, scale)
        after = (match["after"] or "").strip().removeprefix("de ")
        unit = "%" if after in ("%", "por cento") else _CURRENCIES.get(after, "")
        unit = unit or _CURRENCIES.get((match["before"] or "").strip(), "")
        noun = (match["noun"] or "").strip()
        shown = text[match.start() : match.end()].strip()
        yield _Number(value, unit, shown, noun in ("min", "minuto", "minutos"))


def _spelled(words: str) -> int:
    total = current = 0
    for word in words.split():
        if scale := _SCALES.get(word):
            total, current = total + (current or 1) * scale, 0
        else:
            current += _WORDS.get(word, 0)
    return total + current


def _scaled(written: str, scale: int) -> str:
    if re.search(r"[/:h]", written):
        return written
    if "," in written or re.fullmatch(r"\d{1,3}(?:\.\d{3})+", written):
        written = written.replace(".", "").replace(",", ".", 1)
    if not re.fullmatch(r"\d{1,20}(?:\.\d{1,20})?", written):
        return written
    return f"{(Decimal(written) * scale).normalize():f}".replace(".", ",")


# -- nomes ---------------------------------------------------------------------
def unsupported_names(outline: Outline, source: str) -> tuple[str, ...]:
    """Nomes próprios, siglas e códigos que não estão nas notas.

    Uma palavra só, no começo da frase e sem outra maiúscula, não é reconhecida como nome.
    """
    known = {_fold(match[0]) for match in _TOKEN.finditer(_composed(source))}
    known |= {part for word in known for part in re.split(r"[-'’.&+#]", word)}
    found = []
    for text in _texts(outline):
        text = _PLACEHOLDER.sub(" | ", _composed(text))
        for words in _names(text):
            if any(_fold(word) not in known | _COMMON for word, sure in words if sure):
                found.append(" ".join(word for word, _ in words))
    return tuple(dict.fromkeys(found))


def _names(text: str) -> Iterator[list[tuple[str, bool]]]:
    """Sequências de palavras com cara de nome; ``sure`` é falso na que só abre a frase."""
    group: list[tuple[str, bool]] = []
    links: list[str] = []
    last = 0
    for match in _TOKEN.finditer(text):
        word, gap = match[0], text[last : match.start()]
        starts = not last or bool(re.search(r"[.!?:;|•“\"(\n—–]", gap))
        last = match.end()
        if group and gap != " ":
            yield group
            group, links = [], []
        if group and word in _LINKS:
            links.append(word)
            continue
        inner = any(char.isupper() for char in word[1:])
        mixed = any(char.isdigit() for char in word) and any(char.isalpha() for char in word)
        code = mixed and not re.fullmatch(r"\d+(?:[.,]\d+)*[a-zºª]+", word)
        if word[0].isupper() or inner or code:
            group += [(link, False) for link in links]
            group.append((word, inner or code or not starts))
        elif group:
            yield group
            group = []
        links = []
    if group:
        yield group
