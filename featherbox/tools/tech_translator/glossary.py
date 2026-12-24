"""Glossário do usuário: leitura, gravação e conferência na tradução (só biblioteca padrão)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from featherbox_kit.data import DataStore

KEY = "glossario"  # nos dados da ferramenta: lista de {"pt", "en"}
MAX_TERMS = 500
MAX_TERM_CHARS = 80


class GlossaryError(ValueError):
    """Mensagem em português, segura para mostrar ao usuário."""


@dataclass(frozen=True)
class Term:
    pt: str
    en: str


def parse_lines(text: str) -> tuple[Term, ...]:
    """Lê "fila = queue", um termo por linha: português antes do "=" e inglês depois.

    Linha vazia ou começada por "#" não conta. Uma linha errada é recusada, para o termo não sumir.
    """
    terms = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        pt, equals, en = line.partition("=")
        term = _term(pt, en)
        if not equals or term is None:
            raise GlossaryError(
                f"Linha {number} do glossário: escreva “fila = queue”, com até {MAX_TERM_CHARS} "
                "caracteres de cada lado."
            )
        terms.append(term)
    unique = tuple(dict.fromkeys(terms))
    if len(unique) > MAX_TERMS:
        raise GlossaryError(f"O glossário tem {len(unique)} termos; o máximo é {MAX_TERMS}.")
    return unique


def to_lines(terms: Iterable[Term]) -> str:
    return "\n".join(f"{term.pt} = {term.en}" for term in terms)


def _term(pt: Any, en: Any) -> Term | None:
    if not isinstance(pt, str) or not isinstance(en, str):
        return None
    pt, en = " ".join(pt.split()), " ".join(en.split())
    if not (0 < len(pt) <= MAX_TERM_CHARS and 0 < len(en) <= MAX_TERM_CHARS):
        return None
    # Com "=" ou "#" no lugar errado, o termo não voltaria igual ao ser mostrado e salvo.
    return None if "=" in pt or pt.startswith("#") else Term(pt, en)


def load(data: DataStore) -> tuple[Term, ...]:
    """O glossário salvo. O que não for termo é ignorado, e só os primeiros 500 valem."""
    saved = data.get(KEY)
    terms = {}
    for item in saved if isinstance(saved, list) else ():
        term = _term(item.get("pt"), item.get("en")) if isinstance(item, dict) else None
        if term is not None:
            terms[term] = None
            if len(terms) == MAX_TERMS:
                break
    return tuple(terms)


def unread(data: DataStore, terms: tuple[Term, ...]) -> int:
    """Quantos itens salvos ``load`` deixou de fora: salvar de novo os apagaria."""
    saved = data.get(KEY)
    if saved is None:
        return 0
    return len(saved) - len(terms) if isinstance(saved, list) else 1


def store(data: DataStore, terms: Iterable[Term]) -> None:
    terms = tuple(terms)
    if terms:
        data.set(KEY, [{"pt": term.pt, "en": term.en} for term in terms])
    else:
        data.delete(KEY)


# -- uso no texto --------------------------------------------------------------
def _forms(word: str, english: bool) -> set[str]:
    """A palavra no singular e no plural, pelas regras comuns. Não reconhece verbo conjugado."""
    forms = {word}
    if not word[-1:].isalpha():
        return forms
    singular = {word}
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        singular.add(word[:-1])
        if word.endswith("es"):
            singular.add(word[:-2])
        if english and word.endswith("ies"):
            singular.add(word[:-3] + "y")
        if not english and word.endswith("ões"):
            singular.add(word[:-3] + "ão")
        if not english and word.endswith("ns"):
            singular.add(word[:-2] + "m")
        if not english and word.endswith("is"):
            singular.add(word[:-2] + "l")
    for base in singular:
        forms |= {base, base + "s", base + "es"}
        if english and base.endswith("y"):
            forms.add(base[:-1] + "ies")
        if not english and base.endswith("ão"):
            forms |= {base[:-2] + "ões", base[:-2] + "ães"}
        if not english and base.endswith("m"):
            forms.add(base[:-1] + "ns")
        if not english and base.endswith("l"):
            forms.add(base[:-1] + "is")
    return forms


@lru_cache(maxsize=4 * MAX_TERMS)
def _pattern(phrase: str, english: bool) -> tuple[str, re.Pattern[str]]:
    """O começo comum, que descarta rápido, e a expressão com as variações de cada palavra."""
    words = phrase.casefold().split()
    options = [sorted(_forms(word, english), key=len, reverse=True) for word in words]
    prefix = words[0]
    while not all(form.startswith(prefix) for form in options[0]):
        prefix = prefix[:-1]
    body = r"[\s-]+".join(f"(?:{'|'.join(map(re.escape, forms))})" for forms in options)
    return prefix, re.compile(rf"(?<!\w){body}(?!\w)")


def _take(text: str, phrase: str, english: bool) -> tuple[str, int]:
    """Quantas vezes o termo aparece, e o texto sem elas."""
    prefix, pattern = _pattern(phrase, english)
    return pattern.subn("\n", text) if prefix in text else (text, 0)


def _sides(term: Term, direction: str) -> tuple[str, str]:
    return (term.en, term.pt) if direction == "en-pt" else (term.pt, term.en)


def present(terms: Iterable[Term], source: str, direction: str) -> tuple[Term, ...]:
    """Os termos que aparecem no original, no singular ou no plural."""
    folded = source.casefold()
    english = direction == "en-pt"
    return tuple(t for t in terms if _take(folded, _sides(t, direction)[0], english)[1])


def misses(terms: Iterable[Term], source: str, target: str, direction: str) -> tuple[Term, ...]:
    """Termos que aparecem menos vezes na tradução do que no original.

    "fila de espera" não conta como "fila", se os dois estão no glossário. Com duas traduções para o
    mesmo termo, qualquer uma serve. Verbo conjugado e pronome no lugar do termo dão alarme falso.
    """
    groups: dict[str, list[Term]] = {}
    for term in terms:
        groups.setdefault(_sides(term, direction)[0].casefold(), []).append(term)
    source, target = source.casefold(), target.casefold()
    english = direction == "en-pt"
    counted: list[tuple[list[Term], int]] = []
    for phrase in sorted(groups, key=len, reverse=True):
        source, count = _take(source, phrase, english)
        if count:
            counted.append((groups[phrase], count))
    options: dict[str, int] = {}
    chosen = {_sides(term, direction)[1].casefold() for group, _ in counted for term in group}
    for phrase in sorted(chosen, key=len, reverse=True):
        target, options[phrase] = _take(target, phrase, not english)
    needed: dict[frozenset[str], int] = {}
    keys = []
    for group, count in counted:
        key = frozenset(_sides(term, direction)[1].casefold() for term in group)
        needed[key] = needed.get(key, 0) + count  # dois termos com a mesma tradução somam
        keys.append(key)
    wrong = {key for key, count in needed.items() if sum(map(options.get, key)) < count}
    return tuple(g[0] for (g, _), key in zip(counted, keys, strict=True) if key in wrong)
