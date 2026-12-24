"""Regras de leitura de valores, datas, horas, medidas e números em português do Brasil.

O que é ambíguo ou inválido é lido ao pé da letra. As repetições das expressões têm limite, para
texto hostil não travar.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable

from .numerals import cardinal, decimal, digits
from .rules import Rule

# Espaços que podem ficar entre o número e o símbolo, inclusive o inseparável.
_S = r"[ \t\u00a0\u2009\u202f]{0,3}"
_START = r"(?<!\w)(?<![0-9][.,/:])"
_END = r"(?!\w)(?![.,/:][0-9])"
_SIGN = (
    r"(?:(?<![\w)\]%.,/:$°-])(?P<sign>[-−])(?=[0-9])|"
    r"(?:(?<!\w)|(?<=[0-9][xX]))(?<![0-9][.,/:]))"
)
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
        # o algarismo vizinho também é trocado: só um dos dois põe o espaço
        last = match.group()[-1]
        spaced_ahead = following.isdigit() and last.isalnum() and not last.isdigit()
        if before.isalnum() and not before.isdigit() and after[0].isalnum():
            after = " " + after
        if following.isalnum() and not spaced_ahead and after[-1].isalnum():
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


# Datas e frações

_MONTHS = (
    "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro"
).split()
_FRACTIONS = "- - meio terço quarto quinto sexto sétimo oitavo nono".split()
_GLYPHS = {"½": (1, 2), "¼": (1, 4), "¾": (3, 4), "⅓": (1, 3), "⅔": (2, 3)}
# Depois destas palavras, "12/2026" é número de documento, não mês e ano.
_DOCUMENT = re.compile(
    r"(?:\bn\.?[º°o]\.?|\b(?:lei|edital|processo|decreto|portaria|resolução|contrato|pregão|ofício|"
    r"protocolo|súmula|apto\.?|apartamento|bloco|sala|versão|nota))\s{0,3}$",
    re.IGNORECASE,
)


def _day_month(day: int, month: int, year: int) -> str | None:
    try:
        datetime.date(year, month, day)
    except ValueError:
        return None
    return f"{'primeiro' if day == 1 else cardinal(day)} de {_MONTHS[month - 1]}"


def _full_date(match: re.Match[str]) -> str | None:
    year = match["y"]
    if len(year) == 4 and not 1000 <= int(year) <= 2999:
        return None
    number = int(year) if len(year) == 4 else 2000 + int(year)
    spoken = _day_month(int(match["d"]), int(match["m"]), number)
    return spoken and f"{spoken} de {_integer(year)}"


def _short_date(match: re.Match[str]) -> str | None:
    if _DOCUMENT.search(_before(match)):
        return None
    return _day_month(int(match["d"].rstrip("º")), int(match["m"]), 2000)


def _month_year(match: re.Match[str]) -> str | None:
    month, year = int(match["m"]), int(match["y"])
    if _DOCUMENT.search(_before(match)) or not (1 <= month <= 12 and 1000 <= year <= 2999):
        return None
    return f"{_MONTHS[month - 1]} de {cardinal(year)}"


def _part(top: int, bottom: int) -> str:
    return f"{cardinal(top)} {_FRACTIONS[bottom]}{'' if top == 1 else 's'}"


def _mixed(match: re.Match[str]) -> str:
    part = _part(int(match["n"]), int(match["b"]))
    return f"{cardinal(int(match['w']))} e {part}" if match["w"] else part


def _glyph(match: re.Match[str]) -> str:
    before, _ = _neighbors(match)
    part = _part(*_GLYPHS[match.group()])
    return f"e {part}" if before.isdigit() else part


_SEPARATORS = {".": " ponto ", ",": " vírgula ", "/": " barra ", ":": ", "}


def _literal(match: re.Match[str]) -> str:
    """Números emendados que não formam nada conhecido: cada um e o sinal entre eles."""
    pieces = re.split(r"([.,/:])", match.group())
    marks = pieces[1::2]
    listed = len(marks) > 1 and set(marks) == {","}  # "1,2,3" é uma lista
    return "".join(
        (", " if listed else _SEPARATORS[piece]) if index % 2 else _integer(piece)
        for index, piece in enumerate(pieces)
    )


_DATES = (
    _rule(
        "data",
        _START + r"24/7" + _END,
        lambda match: "vinte e quatro horas por dia, sete dias por semana",
    ),
    _rule(
        "data",
        _START + r"(?P<d>[0-9]{1,2})º?/(?P<m>[0-9]{1,2})/(?P<y>[0-9]{4}|[0-9]{2})" + _END,
        _full_date,
    ),
    _rule(
        "data",
        _START + r"(?P<d>[0-9]{1,2})(?P<sep>[.-])(?P<m>[0-9]{1,2})(?P=sep)(?P<y>[0-9]{4})" + _END,
        _full_date,
    ),
    _rule("data", _START + r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})" + _END, _full_date),
    _rule("data", _START + r"(?P<m>[0-9]{2})/(?P<y>[0-9]{4})" + _END, _month_year),
    _rule("data", _START + r"(?P<d>[0-9]{2}|1º)/(?P<m>[0-9]{2})" + _END, _short_date),
    _rule(
        "fração",
        _START + r"(?:(?P<w>[1-9][0-9]?) )?(?P<n>[1-9])/(?P<b>[2-9])" + _END,
        _mixed,
    ),
    _rule("fração", "[½¼¾⅓⅔]", _glyph),
)
_LITERALS = (
    _rule("número", _START + r"[0-9]{1,15}(?:[.,/:][0-9]{1,15}){1,20}(?![0-9])", _literal),
    # o que sobrar de uma sequência mais longa que o limite acima
    _rule("número", r"(?<=[0-9])[.,/:](?=[0-9])", lambda match: _SEPARATORS[match.group()]),
)


# Horas

_AT = re.compile(r"(?:^|\W)(?:[àáa]s|das|pelas)\s{1,3}$", re.IGNORECASE)
_AT_ONE = re.compile(r"(?:^|\W)(?:[àa]|da|pela)\s{1,3}$", re.IGNORECASE)


def _count(value: int, one: str, many: str, *, feminine: bool = False) -> str:
    return f"{cardinal(value, feminine=feminine)} {one if value < 2 else many}"


def _clock(match: re.Match[str], hour: int, minute: int, second: int) -> str:
    before = _before(match)
    at = _AT.search(before) or (hour == 1 and _AT_ONE.search(before))
    if at and 1 <= hour <= 23 and minute and not second:
        return f"{cardinal(hour, feminine=True)} e {cardinal(minute)}"
    parts = [_count(hour, "hora", "horas", feminine=True)]
    if minute:
        parts.append(_count(minute, "minuto", "minutos"))
    if second:
        parts.append(_count(second, "segundo", "segundos"))
    return _list(parts)


def _hours(match: re.Match[str]) -> str:
    minute = match["m"] or match["m2"] or "0"
    return _clock(match, int(match["h"]), int(minute), int(match["s"] or 0))


def _colon(match: re.Match[str]) -> str | None:
    hour, minute, second = int(match["h"]), int(match["m"]), int(match["s"] or 0)
    if hour > 24 or (hour == 24 and (minute or second)):
        return None
    return _clock(match, hour, minute, second)


_TIMES = (
    _rule(
        "hora",
        _START + rf"(?P<h>[0-9]{{1,3}}){_S}[hH](?:(?:rs?|s)(?!\w)|"
        rf"(?:(?P<m>[0-5][0-9])(?:{_S}min|m)?|{_S}(?P<m2>[0-5]?[0-9]){_S}min)"
        rf"(?:{_S}(?P<s>[0-5]?[0-9]){_S}(?:seg|s))?)?" + _END,
        _hours,
    ),
    _rule(
        "hora",
        _START + rf"(?P<m>[0-9]{{1,3}}){_S}min{_S}(?P<s>[0-5]?[0-9]){_S}(?:seg|s)" + _END,
        lambda match: (
            f"{_count(int(match['m']), 'minuto', 'minutos')} e "
            f"{_count(int(match['s']), 'segundo', 'segundos')}"
        ),
    ),
    _rule(
        "hora",
        _START + r"(?P<h>[0-9]{1,2}):(?P<m>[0-5][0-9])(?::(?P<s>[0-5][0-9]))?"
        rf"(?:{_S}[hH](?:rs?|s)?(?!\w))?" + _END,
        _colon,
    ),
    _rule(
        "placar",
        _START + r"([0-9]{1,2}):([0-9])" + _END,
        lambda match: f"{cardinal(int(match[1]))} a {cardinal(int(match[2]))}",
    ),
    # "10-12h": o primeiro número também é hora
    _rule(
        "hora",
        _START + r"[0-9]{1,2}(?=[-–][0-9]{1,2}(?:[hH]|:[0-5][0-9]))",
        lambda match: cardinal(int(match.group()), feminine=True),
    ),
    _rule(
        "intervalo",
        rf"(?:(?<=[0-9][hH])|(?<=[0-9]:[0-9]{{2}})){_S}[-–]{_S}(?=[0-9])",
        lambda match: " a ",
    ),
    _rule("intervalo", r"(?<=[0-9])[-–](?=[0-9]{1,2}(?:[hH]|:[0-5][0-9]))", lambda match: " a "),
)


# Da mais específica para a mais geral.
RULES: tuple[Rule, ...] = (
    *_MONEY,
    *_DATES,
    *_TIMES,
    *_LITERALS,
)
