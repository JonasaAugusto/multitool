"""Regras de leitura de valores, datas, horas, medidas e números em português do Brasil.

O que é ambíguo ou inválido é lido ao pé da letra. As repetições das expressões têm limite, para
texto hostil não travar.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable

from .numerals import cardinal, decimal, digits, ordinal, roman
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


# Medidas e porcentagem. Minúscula e maiúscula importam onde mudam o sentido (m, M; g, G).

_UNITS: dict[str, tuple[str, str, bool]] = {
    # símbolo: singular, plural, feminino
    "km": ("quilômetro", "quilômetros", False),
    "m": ("metro", "metros", False),
    "cm": ("centímetro", "centímetros", False),
    "mm": ("milímetro", "milímetros", False),
    "km²": ("quilômetro quadrado", "quilômetros quadrados", False),
    "m²": ("metro quadrado", "metros quadrados", False),
    "cm²": ("centímetro quadrado", "centímetros quadrados", False),
    "m³": ("metro cúbico", "metros cúbicos", False),
    "cm³": ("centímetro cúbico", "centímetros cúbicos", False),
    "ha": ("hectare", "hectares", False),
    "kg": ("quilo", "quilos", False),
    "g": ("grama", "gramas", False),
    "mg": ("miligrama", "miligramas", False),
    "mcg": ("micrograma", "microgramas", False),
    "t": ("tonelada", "toneladas", True),
    "l": ("litro", "litros", False),
    "L": ("litro", "litros", False),
    "ml": ("mililitro", "mililitros", False),
    "km/h": ("quilômetro por hora", "quilômetros por hora", False),
    "m/s": ("metro por segundo", "metros por segundo", False),
    "km/l": ("quilômetro por litro", "quilômetros por litro", False),
    "min": ("minuto", "minutos", False),
    "s": ("segundo", "segundos", False),
    "seg": ("segundo", "segundos", False),
    "ms": ("milissegundo", "milissegundos", False),
    "V": ("volt", "volts", False),
    "kV": ("quilovolt", "quilovolts", False),
    "W": ("watt", "watts", False),
    "kW": ("quilowatt", "quilowatts", False),
    "MW": ("megawatt", "megawatts", False),
    "kWh": ("quilowatt-hora", "quilowatts-hora", False),
    "mAh": ("miliampere-hora", "miliamperes-hora", False),
    "Hz": ("hertz", "hertz", False),
    "kHz": ("quilohertz", "quilohertz", False),
    "MHz": ("megahertz", "megahertz", False),
    "GHz": ("gigahertz", "gigahertz", False),
    "KB": ("quilobyte", "quilobytes", False),
    "MB": ("megabyte", "megabytes", False),
    "GB": ("gigabyte", "gigabytes", False),
    "TB": ("terabyte", "terabytes", False),
    "kbps": ("quilobit por segundo", "quilobits por segundo", False),
    "Mbps": ("megabit por segundo", "megabits por segundo", False),
    "Gbps": ("gigabit por segundo", "gigabits por segundo", False),
    "MB/s": ("megabyte por segundo", "megabytes por segundo", False),
    "dB": ("decibel", "decibéis", False),
    "cal": ("caloria", "calorias", True),
    "kcal": ("quilocaloria", "quilocalorias", True),
    "cv": ("cavalo", "cavalos", False),
    "px": ("pixel", "pixels", False),
    "pol": ("polegada", "polegadas", True),
    "rpm": ("rotação por minuto", "rotações por minuto", True),
    "bpm": ("batimento por minuto", "batimentos por minuto", False),
    "°C": ("grau Celsius", "graus Celsius", False),
    "°F": ("grau Fahrenheit", "graus Fahrenheit", False),
    "°": ("grau", "graus", False),
}
# Grafias comuns que só têm um sentido.
_SAME_UNIT = {
    "KM": "km", "Km": "km", "CM": "cm", "KG": "kg", "Kg": "kg", "mL": "ml", "ML": "ml",
    "km2": "km²", "m2": "m²", "cm2": "cm²", "m3": "m³", "cm3": "cm³", "µg": "mcg",
    "KM/H": "km/h", "Km/h": "km/h", "km/L": "km/l", "kwh": "kWh", "KWh": "kWh",
    "kB": "KB", "kb": "KB", "mb": "MB", "gb": "GB", "tb": "TB", "ºC": "°C", "ºF": "°F",
}  # fmt: skip
_UNITS.update({alias: _UNITS[symbol] for alias, symbol in _SAME_UNIT.items()})
_UNIT = "|".join(re.escape(symbol) for symbol in sorted(_UNITS, key=len, reverse=True))
_PER = {
    "h": "hora", "hora": "hora", "min": "minuto", "s": "segundo", "dia": "dia", "mês": "mês",
    "ano": "ano", "semana": "semana", "noite": "noite", "kg": "quilo", "g": "grama", "l": "litro",
    "L": "litro", "km": "quilômetro", "m²": "metro quadrado", "m2": "metro quadrado",
    "pessoa": "pessoa", "unidade": "unidade", "aluno": "aluno",
}  # fmt: skip
_PLACE = re.compile(
    r"\s{1,3}(?:lugar|andar|dia|turno|ano|bimestre|trimestre|semestre|grau|colocad[oa]|tempo|"
    r"período|de (?:janeiro|maio|abril|setembro))(?!\w)"
)


def _signed(match: re.Match[str], number: str, *, feminine: bool = False) -> str:
    spoken = decimal(number, feminine=feminine)
    return f"menos {spoken}" if match["sign"] else spoken


def _single(number: str) -> bool:
    return number.partition(",")[0] in ("0", "1")


def _measure(match: re.Match[str]) -> str | None:
    number = match["number"]
    if match["unit"] == "°" and _PLACE.match(match.string, match.end()):
        return None  # "1° lugar" é ordinal
    one, many, feminine = _UNITS[match["unit"]]
    if match["thousand"]:
        spoken = "mil" if number == "1" else _signed(match, number, feminine=feminine) + " mil"
        return f"{spoken} {many}"
    name = one if _single(number) else many
    return f"{_signed(match, number, feminine=feminine)} {name}"


def _fraction_unit(match: re.Match[str]) -> str:
    name = _UNITS[match["unit"]][0]
    return f" {name}" if re.search(r"(?<![0-9])1/$", _before(match)[:-1]) else f" de {name}"


_SIZE = r"[0-9]{1,5}(?:,[0-9]{1,3})?"
_MEASURES = (
    _rule(
        "porcentagem",
        _SIGN + rf"(?P<number>{_NUMBER}){_S}%",
        lambda match: _signed(match, match["number"]) + " por cento",
    ),
    _rule("intervalo", r"(?<=[0-9]%)[-–](?=[0-9])", lambda match: " a "),
    _rule(
        "medida",
        _SIGN + rf"(?P<number>{_NUMBER})(?:{_S}(?P<thousand>mil) )?{_S}(?P<unit>{_UNIT})" + _END,
        _measure,
    ),
    _rule(
        "medida",
        r"(?:(?<=[0-9])|(?<=[0-9] mil))/(?P<per>" + "|".join(_PER) + ")" + _END,
        lambda match: f" por {_PER[match['per']]}",
    ),
    # "3/4 kg": três quartos de quilo
    _rule("medida", rf"(?<=/[2-9]){_S}(?P<unit>{_UNIT})" + _END, _fraction_unit),
    # "10x15 cm" é "dez por quinze"; "10x de R$ 50" é "dez vezes"
    _rule(
        "medida",
        rf"(?<=[0-9]){_S}[xX×]{_S}(?={_SIZE}(?:{_S}[xX×]{_S}{_SIZE})?{_S}(?:mm|cm|m|km|px)(?!\w))",
        # o número colado em letra já põe o próprio espaço
        lambda match: (
            ("" if match.group()[0].isalpha() else " ")
            + "por"
            + ("" if match.group()[-1].isalpha() else " ")
        ),
    ),
    _rule(
        "vezes",
        _START + r"(?P<number>[0-9]{1,3})[xX]" + _END,
        lambda match: _count(int(match["number"]), "vez", "vezes", feminine=True),
    ),
    _rule("número", r"(?<=[0-9])²", lambda match: "ao quadrado"),
    _rule("número", r"(?<=[0-9])³", lambda match: "ao cubo"),
)


# Ordinais, artigos e romanos

_ROMAN = r"[IVXLC]{1,12}"
_CENTURY = re.compile(
    rf"(?:séculos?|sécs?\.)\s{{1,3}}(?:{_ROMAN}(?:, | e | a | ao |[-–/])){{0,3}}$", re.IGNORECASE
)
# Depois destas palavras o romano é um número comum: "capítulo quatro".
_NUMBERED = re.compile(
    r"(?<!\w)(?:capítulos?|cap\.|títulos?|volumes?|vol\.|tomo|livro|partes?|ato|cena|fases?|anexos?|"
    r"incisos?|seção|seções|item|itens|unidade|módulo|etapa|tipo|nível|grau|classe|categoria|"
    rf"apêndice|tabela|figura|quadro)\s{{1,3}}(?:{_ROMAN}(?:, | e | a | ao |[-–/])){{0,3}}$",
    re.IGNORECASE,
)
_KINGS = (
    "Afonso|Alberto|Alexandre|Bento|Bonifácio|Carlos|Clemente|Constantino|Cristiano|Duarte|Eduardo|"
    "Felipe|Fernando|Filipe|Francisco|Frederico|Gregório|Guilherme|Henrique|Inocêncio|João|Jorge|"
    "José|Júlio|Leão|Leopoldo|Luís|Luiz|Manuel|Napoleão|Nicolau|Paulo|Pedro|Pio|Ramsés|Ricardo|"
    "Sancho|Sebastião|Sisto|Urbano"
)
_QUEENS = "Catarina|Elizabeth|Isabel|Margarida|Maria|Vitória"
_KING = re.compile(
    rf"(?<!\w)(?:(?:{_KINGS})|(?:Dom|D\.|Papa|Rei|Imperador|Czar|Faraó) [A-ZÀ-Þ]\w{{1,20}}) $"
)
_QUEEN = re.compile(rf"(?<!\w)(?:(?:{_QUEENS})|(?:Dona|Rainha|Imperatriz) [A-ZÀ-Þ]\w{{1,20}}) $")
_EVENT = re.compile(
    r" (?:(Guerra|Copa|Conferência|Jornada|Semana|Bienal|Mostra|Olimpíada)|"
    r"Congresso|Encontro|Simpósio|Seminário|Fórum|Festival|Concurso|Salão|Prêmio)(?!\w)"
)


def _named(value: int, *, feminine: bool = False) -> str:
    """Reis, papas e séculos: ordinal até dez, cardinal depois."""
    return ordinal(value, feminine=feminine) if value <= 10 else cardinal(value)


def _roman(match: re.Match[str]) -> str | None:
    text = match.group()
    value = roman(text)
    if value is None or text in ("L", "C"):  # "tipo C" é letra
        return None
    before = _before(match)
    if _CENTURY.search(before):
        return _named(value)
    if _NUMBERED.search(before):
        return cardinal(value)
    # "Pedro I. Silva" é um nome abreviado
    initial = len(text) == 1 and re.compile(r"\. ?[A-ZÀ-Þ]").match(match.string, match.end())
    if not initial:
        if _KING.search(before):
            return _named(value)
        if _QUEEN.search(before):
            return _named(value, feminine=True)
    event = _EVENT.match(match.string, match.end())
    if event and value <= 999:
        spoken = ordinal(value, feminine=event[1] is not None)
        return spoken.capitalize()
    return None


def _cased(match: re.Match[str], word: str) -> str:
    return word.capitalize() if match.group()[0].isupper() else word


_ORDINALS = (
    _rule(
        "ordinal",
        _START + r"(?P<number>[1-9][0-9]{0,2})\.?(?P<mark>[ºª°])(?!\w)",
        lambda match: ordinal(int(match["number"]), feminine=match["mark"] == "ª"),
    ),
    _rule(
        "ordinal",
        _START + r"1\.?000(?P<mark>[ºª])(?!\w)",
        lambda match: "milésima" if match["mark"] == "ª" else "milésimo",
    ),
    _rule("artigo", rf"§§{_S}(?=[0-9])", lambda match: "parágrafos "),
    _rule("artigo", rf"§{_S}(?=\w)", lambda match: "parágrafo "),
    _rule(
        "artigo",
        rf"(?<!\w)[Aa]rt(?P<many>s?)\.{_S}(?=[0-9])",
        lambda match: _cased(match, "artigos " if match["many"] else "artigo "),
    ),
    _rule(
        "número",
        rf"(?<!\w)[Nn](?P<many>s?)\.?[º°]\.?{_S}(?=[0-9])",
        lambda match: _cased(match, "números " if match["many"] else "número "),
    ),
    _rule("romano", rf"(?<!\w){_ROMAN}(?!\w)", _roman),
)


# Telefones e documentos: algarismo por algarismo


def _groups(match: re.Match[str]) -> str:
    return ", ".join(digits(group) for group in re.findall(r"[0-9]+", match.group()))


def _phone(match: re.Match[str]) -> str | None:
    first, second = match["first"], match["second"]
    years = 1000 <= int(first) < int(second) <= 2999
    if years and not match["country"] and "(" not in match.group():
        return None  # "2020-2026" é intervalo de anos
    parts = ["mais cinquenta e cinco"] if match["country"] else []
    area = match["area"] or match["bare"]
    if area:
        parts.append(cardinal(int(area)))
    return ", ".join((*parts, digits(first, half=True), digits(second, half=True)))


_DOCUMENTS = (
    _rule(
        "telefone",
        rf"(?<![\w)-])(?<![0-9][.,/:])(?P<country>\+55{_S})?"
        rf"(?:\({_S}0?(?P<area>[1-9][0-9]){_S}\){_S}|(?P<bare>[1-9][0-9])[ -])?"
        r"(?P<first>9 ?[0-9]{4}|[2-9][0-9]{3}|(?<=[) ])[0-9]{4}|[12][0-9]{3})"
        r"(?:-|(?<=\) [0-9]{4}) |(?<=\) [0-9]{5}) )(?P<second>[0-9]{4})(?![\w-])" + _END,
        _phone,
    ),
    _rule(
        "telefone",
        _START + r"0(?P<prefix>[3589]00)[ -](?P<a>[0-9]{3})[ -]?(?P<b>[0-9]{4})(?!-)" + _END,
        lambda match: (
            f"zero {cardinal(int(match['prefix']))}, {digits(match['a'], half=True)}, "
            f"{digits(match['b'], half=True)}"
        ),
    ),
    _rule(
        "documento",
        _START + r"(?:[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}"  # CPF
        r"|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}"  # CNPJ
        r"|[0-9]{1,2}\.[0-9]{3}\.[0-9]{3}-[0-9]"  # RG
        r"|[0-9]{2}\.?[0-9]{3}-[0-9]{3}"  # CEP
        r"|[0-9]{7}-[0-9]{2}\.[0-9]{4}\.[0-9]\.[0-9]{2}\.[0-9]{4}"  # processo judicial
        r"|[0-9]{4}(?: [0-9]{4}){3})(?!-)" + _END,  # cartão
        _groups,
    ),
    # três ou mais grupos com hífen: código, não intervalo
    _rule("documento", _START + r"[0-9]{1,15}(?:-[0-9]{1,15}){2,10}+" + _END, _groups),
    _rule(
        "documento",
        r"(?:(?<=CPF )|(?<=CPF: )|(?<=CNPJ )|(?<=CNPJ: )|(?<=CEP )|(?<=CEP: )|(?<=RG )|(?<=RG: ))"
        r"[0-9]{5,14}" + _END,
        _groups,
    ),
)


# Concordância. A lista pode errar; por isso a tela mostra cada troca e deixa editar o texto.

_FEMININE = frozenset(
    "árvore arte atitude ave base chave classe colher cor crise cruz dor equipe espécie face fase "
    "flor fonte foto frase gente hipótese lei luz mãe mão metade moto mulher nave neve noite nuvem "
    "ordem parede parte pele ponte rede saúde sede semente série superfície tarde tese torre tribo "
    "vez voz amizade vontade virtude análise síntese dose greve febre capital filial raiz atriz "
    "matriz diretriz cicatriz mente corrente morte sorte".split()
)
_FEMININE_PLURALS = frozenset(
    "árvores artes atitudes aves bases chaves classes colheres cores crises cruzes dores equipes "
    "espécies faces fases flores fontes fotos frases gentes hipóteses leis luzes mães mãos metades "
    "motos mulheres naves neves noites nuvens ordens paredes partes peles pontes redes sedes "
    "sementes séries superfícies tardes teses torres tribos vezes vozes amizades vontades virtudes "
    "análises sínteses doses greves febres capitais filiais raízes atrizes matrizes diretrizes "
    "cicatrizes mentes correntes mortes".split()
)
_MASCULINE = frozenset(
    "dia mapa planeta cometa grama quilograma miligrama cinema clima drama trauma fantasma plasma "
    "prisma pijama gorila panda samba guia papa poeta profeta pirata patriarca monarca astronauta "
    "internauta atleta colega camarada pediatra psiquiatra delta karma coma aroma idioma diploma "
    "sintoma hematoma axioma genoma dogma enigma estigma paradigma carisma magma panorama "
    "telegrama programa diagrama organograma fluxograma holograma "
    "para da na a uma cada contra agora ainda nada era seria fica nova nenhuma toda "
    "coração corações".split()
)
_FEMININE_ISTA = frozenset("lista pista vista revista entrevista conquista crista".split())
_LABEL = re.compile(
    r"(?<!\w)(?:número|n[º°]|dia|página|pág\.|capítulo|item|sala|etapa|versão|artigo|"
    r"questão|figura|tabela|fase|nível|linha|coluna|opção)\s{1,3}$",
    re.IGNORECASE,
)
_NOUN = re.compile(
    rf"(?:(?:[-–]|\s{{1,2}}(?:a|e|ou)\s{{1,2}}){_NUMBER})?(?:[ \u00a0]mil)?"
    r"[ \u00a0]{1,2}([^\W\d_]{1,30})"
)
_HOUR_AFTER = re.compile(r"(?:^|\W)[àá]s\s{1,3}$", re.IGNORECASE)


def feminine_noun(word: str) -> bool:
    """Diz se o substantivo pede "duas" e "duzentas". Na dúvida, masculino."""
    word = word.lower()
    if word in _FEMININE or word in _FEMININE_PLURALS:
        return True
    single = word[:-1] if word.endswith("as") else word
    if word in _MASCULINE or single in _MASCULINE:
        return False
    if single.endswith("ista"):
        return single in _FEMININE_ISTA
    if single.endswith(("ema", "grama")):
        return single in ("gema", "algema")
    return word.endswith(
        ("a", "as", "agem", "agens", "dade", "dades", "ção", "ções", "são", "sões")
    )


def _counts_feminine(match: re.Match[str], number: str) -> bool:
    before = _before(match)
    if _LABEL.search(before):
        return False
    found = _NOUN.match(match.string, match.end())
    word = found[1] if found else ""
    # de 2 em diante o que se conta está no plural: "2 para" não é "duas"
    counted = _single(number) or word.endswith("s")
    if word and counted and feminine_noun(word):
        return True
    hour = number.isdigit() and 1 <= int(number) <= 23 and _HOUR_AFTER.search(before)
    return bool(hour) and not (word and counted)


# Números restantes


def _plain(match: re.Match[str]) -> str:
    number = match["number"]
    sign = "menos " if match["sign"] else ""
    if number.isdigit() and (len(number) > 1 and number[0] == "0"):
        return sign + digits(number)
    return sign + decimal(number, feminine=_counts_feminine(match, number))


def _address(match: re.Match[str]) -> str | None:
    """ "192.168.100.200" tem cara de milhar, mas é endereço de rede."""
    parts = match.group().split(".")
    if any(int(part) > 255 or (len(part) > 1 and part[0] == "0") for part in parts):
        return None
    return _literal(match)


_NUMBERS = (
    _rule(
        "versão",
        r"(?<!\w)[vV]\.? ?(?P<number>[0-9]{1,5}(?:\.[0-9]{1,5}){1,5})" + _END,
        lambda match: "versão " + " ponto ".join(map(_integer, match["number"].split("."))),
    ),
    _rule("número", _START + r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}" + _END, _address),
    # número de lei: "8.078/90"
    _rule(
        "número",
        _START + r"(?P<number>[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,3})/(?P<year>[0-9]{2,4})" + _END,
        lambda match: f"{decimal(match['number'])} barra {_integer(match['year'])}",
    ),
    _rule("número", _START + r"1 mil(?!\w)", lambda match: "mil"),
    _rule("número", _SIGN + rf"(?P<number>{_NUMBER})(?![0-9])(?![.,/:][0-9])", _plain),
    *_LITERALS,
    _rule("intervalo", r"(?<=[0-9])[-–](?=[0-9])", lambda match: " a "),
    # rede de segurança: nenhum algarismo sobra
    _rule("número", r"(?<![0-9])[0-9]++", lambda match: _integer(match.group())),
)


# Da mais específica para a mais geral.
RULES: tuple[Rule, ...] = (
    *_MONEY,
    *_DATES,
    *_TIMES,
    *_DOCUMENTS,
    *_MEASURES,
    *_ORDINALS,
    *_NUMBERS,
)
