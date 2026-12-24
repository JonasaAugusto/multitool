"""Regras de leitura de valores, datas, horas, medidas e números em português do Brasil.

O que é ambíguo ou inválido é lido ao pé da letra. As repetições das expressões têm limite, para
texto hostil não travar.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .numerals import cardinal, decimal, digits
from .rules import Rule

# Espaços que podem ficar entre o número e o símbolo, inclusive o inseparável.
_S = r"[ \t\u00a0\u2009\u202f]{0,3}"
_START = r"(?<!\w)(?<![0-9][.,/:])"
_END = r"(?!\w)(?![.,/:][0-9])"
_SIGN = r"(?:(?<![\w)\]%.,/:$°-])(?P<sign>[-−])(?=[0-9])|(?<!\w)(?<![0-9][.,/:]))"
_NUMBER = r"(?:[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,4}|[0-9]{1,15})(?:,[0-9]{1,15})?"


def _neighbors(match: re.Match[str]) -> tuple[str, str]:
    text, (start, end) = match.string, match.span()
    return text[max(0, start - 1) : start], text[end : end + 1]


def _rule(
    kind: str, pattern: str, convert: Callable[[re.Match[str]], str | None], flags: int = 0
) -> Rule:
    """Cria a regra e separa com espaço o que ficaria colado: "5G" vira "cinco G"."""

    def spaced(match: re.Match[str]) -> str | None:
        after = convert(match)
        if not after:
            return None
        before, following = _neighbors(match)
        # algarismo vizinho também é trocado e já põe o próprio espaço
        if before.isalnum() and not before.isdigit() and after[0].isalnum():
            after = " " + after
        if following.isalnum() and after[-1].isalnum():
            after += " "
        return after

    return Rule(kind, re.compile(pattern, flags), spaced)


def _before(match: re.Match[str]) -> str:
    return match.string[max(0, match.start() - 40) : match.start()]


def _integer(text: str, *, feminine: bool = False) -> str:
    """Zero à esquerda ou mais de 15 algarismos: um por um."""
    if len(text) > 15 or (len(text) > 1 and text[0] == "0"):
        return digits(text)
    return cardinal(int(text), feminine=feminine)


def _list(parts: list[str]) -> str:
    return " e ".join((", ".join(parts[:-1]), parts[-1])) if len(parts) > 1 else parts[0]


# Dinheiro

_CURRENCIES = {
    "R$": ("real", "reais", "centavo", "centavos", False),
    "US$": ("dólar", "dólares", "centavo", "centavos", False),
    "U$": ("dólar", "dólares", "centavo", "centavos", False),
    "€": ("euro", "euros", "centavo", "centavos", False),
    "£": ("libra", "libras", "pêni", "pence", True),
}
_SCALES = {
    "k": ("mil", "mil"),
    "mi": ("milhão", "milhões"),
    "bi": ("bilhão", "bilhões"),
    "tri": ("trilhão", "trilhões"),
}
_SCALE = r"mil|milhão|milhões|bilhão|bilhões|trilhão|trilhões|mi|bi|tri|k"


def _money(match: re.Match[str]) -> str | None:
    symbol = match["symbol"] or match["last"]
    one, many, cent, cents, feminine = _CURRENCIES[symbol.upper()]
    whole, _, fraction = match["amount"].partition(",")
    value = int(whole.replace(".", ""))
    scale = (match["scale"] or "").lower()
    if scale:
        plain = f"{value},{fraction}" if fraction else str(value)
        if scale in _SCALES:
            scale = _SCALES[scale][value >= 2]
        if scale == "mil":
            spoken = "mil" if plain == "1" else f"{decimal(plain, feminine=feminine)} mil"
        else:
            spoken = f"{decimal(plain)} {scale} de"
        spoken = f"{spoken} {many}"
    elif len(fraction) > 2:
        spoken = f"{decimal(f'{value},{fraction}', feminine=feminine)} {many}"
    else:
        # "R$ 5,5" são cinquenta centavos
        small = int(fraction.ljust(2, "0")) if fraction else 0
        parts = []
        if value or not small:
            round_million = value and value % 10**6 == 0
            name = one if value == 1 else many
            link = " de " if round_million else " "
            parts.append(cardinal(value, feminine=feminine) + link + name)
        if small:
            parts.append(f"{cardinal(small)} {cent if small == 1 else cents}")
        spoken = " e ".join(parts)
    return f"menos {spoken}" if match["sign"] or match["inner"] else spoken


_MONEY = (
    _rule(
        "dinheiro",
        r"(?:(?<![\w)\]-])(?P<sign>[-−])" + _S + r"|(?<![\w$]))"
        r"(?:(?P<symbol>US\$|R\$|U\$|€|£)" + _S + r"(?P<inner>[-−])?|(?=[0-9]))"
        rf"(?P<amount>{_NUMBER})"
        rf"(?:{_S}(?P<scale>{_SCALE})(?!\w))?"
        # sem símbolo antes, só vale com ele depois: "10 €"
        rf"(?(symbol)|{_S}(?P<last>€))" + _END,
        _money,
        re.IGNORECASE,
    ),
)


# Da mais específica para a mais geral.
RULES: tuple[Rule, ...] = (*_MONEY,)
