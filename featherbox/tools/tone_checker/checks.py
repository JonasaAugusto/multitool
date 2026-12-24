"""Confere, no computador, o que a IA citou e o que ela mudou. Só biblioteca padrão e o kit.

A comparação reconhece formatos e listas fixas de palavras, não significados: sem aviso não quer
dizer que nada mudou.
"""

from __future__ import annotations

import re
import unicodedata

_CLASSES = ('"“”„‟«»', "'‘’‚‛`´", "-–—―‒‐‑")
_ELLIPSIS = r"(?:…|\.{3})"
_GAP = re.compile(rf"\s*[\[(]?{_ELLIPSIS}[\])]?\s*")
_EDGES = " \t\r\n\"“”„‟«»'‘’‚‛`´"
_CLUSTER = re.compile(r"\s+|…|\.{3}|.[\u0300-\u036f]*", re.DOTALL)
_BEFORE = re.compile(r"\b(?:n[ãa]o|nem|nunca|jamais|sem)\s+[\"“'‘]?$", re.IGNORECASE)
_QUOTED = re.compile(
    r"“([^“”\n]{1,400})”|\"([^\"\n]{1,400})\"|«([^«»\n]{1,400})»|‘([^‘’\n]{2,400})’(?!\w)"
    r"|(?<!\w)'([^'\n]{2,400})'(?!\w)"
)
MIN_PIECE = 3  # letras e números de cada lado das reticências


# -- citação -------------------------------------------------------------------
def find_excerpt(message: str, quote: str) -> str | None:
    """O trecho como está em ``message``, ou None se ele não existir lá.

    Tolera espaço, maiúscula, desenho das aspas e do travessão. Com reticências no meio, cada parte
    precisa existir, na ordem. A negação logo antes entra no trecho, para não inverter o sentido.
    """
    quote = quote.strip(_EDGES)
    if not quote:
        return None
    if span := _find(message, quote, 0):
        return message[slice(*span)]
    pieces = [piece.strip(_EDGES) for piece in _GAP.split(quote)]
    pieces = [piece for piece in pieces if piece]
    if not pieces or len(pieces) > 1 and any(_solid(piece) < MIN_PIECE for piece in pieces):
        return None
    found, position = [], 0
    for piece in pieces:
        span = _find(message, piece, position)
        if span is None:
            return None
        found.append(message[slice(*span)])
        position = span[1]
    return " […] ".join(found)


def unquote_missing(message: str, text: str) -> str:
    """Tira as aspas do que o texto da IA cita e não está em ``message``, e diz isso."""

    def replace(match: re.Match[str]) -> str:
        quote = next(filter(None, match.groups()))
        if find_excerpt(message, quote):
            return match[0]
        return f"{quote} (não está na sua mensagem)"

    return _QUOTED.sub(replace, text)


def _solid(text: str) -> int:
    return sum(map(str.isalnum, text))


def _find(message: str, quote: str, start: int) -> tuple[int, int] | None:
    pattern = "".join(map(_loose, _CLUSTER.findall(unicodedata.normalize("NFC", quote))))
    # Nem palavra nem número cortado ao meio: "500" não é citação de "1.500".
    if quote[0].isalnum():
        pattern = r"(?<!\w)(?<!\d[.,:/])" + pattern
    if quote[-1].isalnum():
        pattern += r"(?![\w\u0300-\u036f])(?![.,:/]\d)"
    match = re.compile(pattern, re.IGNORECASE).search(message, start)
    if match is None:
        return None
    negation = _BEFORE.search(message, max(start, match.start() - 12), match.start())
    return (negation or match).start(), match.end()


def _loose(cluster: str) -> str:
    if cluster.isspace():
        return r"\s+"
    if cluster in ("…", "..."):
        return _ELLIPSIS
    for group in _CLASSES:
        if cluster in group:
            return f"[{re.escape(group)}]"
    apart = unicodedata.normalize("NFD", cluster)
    if apart == cluster:
        return re.escape(cluster)
    return f"(?:{re.escape(cluster)}|{re.escape(apart)})"
