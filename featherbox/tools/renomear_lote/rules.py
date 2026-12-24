"""Regras locais para os nomes novos, sem IA e sem internet."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from . import names
from .plan import Item

Position = Literal["", "before", "after"]
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_WORD = re.compile(r"[^\W_]+")
_SMALL_WORDS = frozenset(
    "a à ao aos as às com d da das de do dos e em na nas no nos o os ou para pela pelas pelo pelos "
    "por sem sob um uma".split()
)


@dataclass(frozen=True)
class Rules:
    """O que fazer com cada nome; sem nada marcado, nada muda.

    ``find`` é texto comum: ``.`` e ``*`` valem por eles mesmos. ``number`` e ``date`` dizem de que
    lado do nome o número e a data de modificação entram. ``spaces`` é o que fica no lugar dos
    espaços.
    """

    find: str = ""
    replace: str = ""
    match_case: bool = False
    prefix: str = ""
    suffix: str = ""
    case: Literal["", "lower", "title"] = ""
    number: Position = ""
    start: int = 1
    digits: int = 3
    date: Position = ""
    strip_accents: bool = False
    spaces: Literal["", "-", "_"] = ""


def apply_rules(items: Sequence[Item], rules: Rules) -> dict[Path, str]:
    """O nome novo de cada arquivo, para passar a ``plan.build``. A extensão nunca muda.

    A ordem é fixa: substituir texto, tirar acentos, maiúsculas e minúsculas, data, número, prefixo
    e sufixo, espaços. A numeração segue a ordem natural (``foto2`` antes de ``foto10``), pasta por
    pasta, sem recomeçar. Se do nome não sobra nada, o resultado é ``""``, que a prévia bloqueia.
    """
    ordered = sorted(
        items,
        key=lambda item: (
            names.natural_key(str(item.path.parent)),
            names.natural_key(item.path.name),
        ),
    )
    return {
        item.path: _new_name(item, rules, rules.start + index) for index, item in enumerate(ordered)
    }


def _new_name(item: Item, rules: Rules, number: int) -> str:
    original, extension = names.split_name(item.path.name)
    stem = names.normal(original)
    if rules.find:
        stem = _replace(stem, rules)
    if rules.strip_accents:
        stem = _without_accents(stem)
    if rules.case == "lower":
        stem = stem.lower()
    elif rules.case == "title":
        stem = _title(stem)
    if not stem.strip():
        return ""
    if rules.date:
        stem = _beside(stem, _day(item.modified), rules.date)
    if rules.number:
        stem = _beside(stem, str(number).zfill(rules.digits), rules.number)
    stem = names.normal(f"{rules.prefix}{stem}{rules.suffix}")
    if stem == names.normal(original) and not rules.spaces:
        return item.path.name  # nenhuma regra teve efeito
    stem = stem.strip()
    if rules.spaces:
        # Em "a - b", o espaço some junto do traço, em vez de virar "a---b".
        stem = re.sub(r"\s*([-_])\s*|\s+", lambda found: found[1] or rules.spaces, stem)
    return stem + extension


def _replace(stem: str, rules: Rules) -> str:
    flags = 0 if rules.match_case else re.IGNORECASE
    new = names.normal(rules.replace)
    return re.sub(re.escape(names.normal(rules.find)), lambda _: new, stem, flags=flags)


def _without_accents(text: str) -> str:
    """Tira os acentos só das letras latinas: em outros alfabetos, a marca muda a letra."""
    kept = []
    latin = False
    for character in unicodedata.normalize("NFD", text):
        if "\u0300" <= character <= "\u036f":
            if latin:
                continue
        else:
            latin = unicodedata.name(character, "").startswith("LATIN ")
        kept.append(character)
    return names.normal("".join(kept))


def _title(stem: str) -> str:
    """Título em português: ``relatório de vendas`` vira ``Relatório de Vendas``.

    Siglas são mantidas, a menos que o nome todo esteja em maiúsculas.
    """
    if stem.isupper():
        stem = stem.lower()
    words = list(_WORD.finditer(stem))
    pieces, end = [], 0
    for index, word in enumerate(words):
        text = word[0]
        if 0 < index < len(words) - 1 and text.lower() in _SMALL_WORDS:
            text = text.lower()
        else:
            text = text[0].upper() + text[1:]
        pieces += [stem[end : word.start()], text]
        end = word.end()
    return "".join(pieces) + stem[end:]


def _day(modified: int) -> str:
    moment = _EPOCH + timedelta(seconds=modified // 10**9)
    try:
        moment = moment.astimezone()
    except (OSError, OverflowError):
        pass  # o Windows não converte datas anteriores a 1970: fica a de Greenwich
    return moment.date().isoformat()


def _beside(stem: str, text: str, side: Position) -> str:
    return f"{text} {stem}" if side == "before" else f"{stem} {text}"
