"""Busca textual da Home (sem IA e sem dependências).

Duas formas de casar:
- search_tools: filtro estrito (todos os termos), usado enquanto se digita;
- match: tolerante a frase em linguagem natural, base do modo sem modelo local.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from featherbox.core.manifest import ToolManifest

# Palavras que não dizem nada sobre a ferramenta procurada.
STOPWORDS = frozenset(
    """a algo algum alguma algumas alguns ao aos as com como da das de do dos e ela ele em essa
    esse esta este eu fazer faz ferramenta gostaria isso isto la me meu meus minha minhas na nada
    nas no nos num numa o os ou para partir pela pelo por pra preciso pro que quero queria se ser
    sobre toda todas todo todos tres um uma umas uns usar varias varios voce dois duas""".split()
)

_WORD = re.compile(r"[a-z0-9]+")

_FORMATS = (
    "mp3|mp4|wav|flac|ogg|opus|m4a|aac|wma|mkv|webm|avi|mov|wmv|gif|jpe?g|png|webp|bmp|tiff?|ico|"
    "svg|pdf|docx?|xlsx?|txt|md|markdown|csv|json|zip|srt|vtt|html?"
)
_LANGUAGES = "ingles|portugues|espanhol|frances|alemao|italiano|japones|chines"
_CONFIG_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        # "mp4 pra mp3", "png -> ico"
        rf"\b(?:{_FORMATS})\s*(?:->|=>|→|\bpra\b|\bpara\b|\bpro\b|\bem\b|\bto\b)\s*(?:{_FORMATS})\b",
        # "converter foto para pdf", "traduzir para inglês", "legenda em srt"
        rf"\b(?:para|pra|pro|em|como)\s+(?:o\s+|um\s+|formato\s+)?(?:{_FORMATS}|{_LANGUAGES})\b",
        r"\b(?:converter|converta|converte|conversao|transformar|transforme)\b",
        r"https?://|\bwww\.",
        r"\b\d+\s*(?:px|pixels?|cores?|minutos?|min|kb|mb|gb|%|slides?|paginas?)(?!\w)",
        r"\b\d{2,5}\s*x\s*\d{2,5}\b",
        r"\bpaginas?\s+\d",
        r"[\"“][^\"”]{2,}[\"”]",
        r":\s+\S{2,}",
    )
)
LONG_QUERY = 140  # acima disso, provavelmente há conteúdo a levar para a ferramenta


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def score(manifest: ToolManifest, query: str) -> int:
    """0 = não casa. Todos os termos precisam aparecer em algum campo."""
    terms = normalize(query).split()
    if not terms:
        return 1
    fields = tool_fields(manifest)
    total = 0
    for term in terms:
        best = max((weight for text, weight in fields if term in normalize(text)), default=0)
        if not best:
            return 0
        total += best
    return total


def search_tools(manifests: Iterable[ToolManifest], query: str) -> list[ToolManifest]:
    ranked = [(score(m, query), index, m) for index, m in enumerate(manifests)]
    return [m for points, _, m in sorted(ranked, key=lambda r: (-r[0], r[1])) if points]


def tool_fields(manifest: ToolManifest) -> tuple[tuple[str, int], ...]:
    """Campos pesquisáveis e seus pesos. Pesos >= STRONG identificam a ferramenta."""
    return (
        (manifest.name, 10),
        (" ".join(manifest.keywords), 6),
        (manifest.category, 3),
        (manifest.description, 2),
    )


STRONG = 5


MAX_TERMS = 40  # texto colado na caixa não pode travar a digitação


def content_terms(query: str) -> list[str]:
    words = _WORD.findall(normalize(query))
    useful = [w for w in words if w not in STOPWORDS]
    return list(dict.fromkeys(useful or words))[:MAX_TERMS]


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 2 and word.endswith("s") else word


def _similar(term: str, word: str) -> float:
    """1 = mesma palavra (ou plural); 0,7 = mesmo radical ou começo de palavra; 0 = nada."""
    if term[0] != word[0]:  # atalho: todo casamento abaixo começa igual
        return 0.0
    term, word = _singular(term), _singular(word)
    if term == word:
        return 1.0
    if len(term) >= 3 and word.startswith(term):
        return 0.7
    shared = 0
    for first, second in zip(term, word, strict=False):
        if first != second:
            break
        shared += 1
    return 0.7 if shared >= 5 and shared >= 0.6 * min(len(term), len(word)) else 0.0


@dataclass(frozen=True)
class TextMatch:
    points: float = 0.0
    coverage: float = 0.0  # fração dos termos úteis encontrados
    strong: bool = False  # todos os termos encontrados estão em campos identificadores


Words = tuple[tuple[frozenset[str], int], ...]


def field_words(fields: Sequence[tuple[str, int]]) -> Words:
    """Palavras de cada campo. Guarde o resultado quando os textos forem grandes."""
    return tuple((frozenset(_WORD.findall(normalize(text))), weight) for text, weight in fields)


def match(fields: Sequence[tuple[str, int]], query: str) -> TextMatch:
    return match_words(field_words(fields), content_terms(query))


def match_words(words: Words, terms: Sequence[str]) -> TextMatch:
    if not terms:
        return TextMatch()
    total, found, strong = 0.0, 0, True
    for term in terms:
        best, best_weight = 0.0, 0
        for group, weight in words:
            quality = 1.0 if term in group else max((_similar(term, w) for w in group), default=0.0)
            if quality * weight > best:
                best, best_weight = quality * weight, weight
        if best:
            total += best
            found += 1
            strong = strong and best_weight >= STRONG
    return TextMatch(total, found / len(terms), bool(found) and strong)


def wants_config(query: str) -> bool:
    """A frase traz algo para pré-configurar (formatos, números, endereço, conteúdo)?"""
    if len(query) > LONG_QUERY:
        return True
    plain = normalize(query)
    return any(pattern.search(plain) for pattern in _CONFIG_PATTERNS)
