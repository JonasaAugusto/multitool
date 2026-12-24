"""Números por extenso em português do Brasil, com gênero. Só biblioteca padrão."""

from __future__ import annotations

import re

LIMIT = 10**15

_UNITS = (
    "zero um dois três quatro cinco seis sete oito nove dez onze doze treze catorze quinze "
    "dezesseis dezessete dezoito dezenove"
).split()
_TENS = "- - vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split()
_HUNDREDS = (
    "- cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos"
).split()
_SCALES = (
    (10**12, "trilhão", "trilhões"),
    (10**9, "bilhão", "bilhões"),
    (10**6, "milhão", "milhões"),
)
_ORDINAL_UNITS = "- primeiro segundo terceiro quarto quinto sexto sétimo oitavo nono".split()
_ORDINAL_TENS = (
    "- décimo vigésimo trigésimo quadragésimo quinquagésimo sexagésimo septuagésimo octogésimo "
    "nonagésimo"
).split()
_ORDINAL_HUNDREDS = (
    "- centésimo ducentésimo trecentésimo quadringentésimo quingentésimo sexcentésimo "
    "septingentésimo octingentésimo noningentésimo"
).split()
_DECIMAL = re.compile(r"([-−]?)([0-9]+|[1-9][0-9]{0,2}(?:\.[0-9]{3})+)(?:,([0-9]+))?")
_ROMAN = re.compile(
    r"(M{0,3})(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})",
)
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _below_thousand(value: int, feminine: bool) -> str:
    if value == 100:
        return "cem"
    parts = []
    if value >= 100:
        word = _HUNDREDS[value // 100]
        parts.append(word[:-2] + "as" if feminine and value >= 200 else word)
        value %= 100
    if value >= 20:
        parts.append(_TENS[value // 10])
        value %= 10
    if value:
        word = _UNITS[value]
        parts.append({"um": "uma", "dois": "duas"}.get(word, word) if feminine else word)
    return " e ".join(parts)


def cardinal(value: int, *, feminine: bool = False) -> str:
    """Escreve um inteiro por extenso, até 999 trilhões. Acima disso, ValueError."""
    if abs(value) >= LIMIT:
        raise ValueError("número grande demais para ler por extenso")
    if value == 0:
        return "zero"
    rest = abs(value)
    groups: list[tuple[int, str]] = []
    for size, one, many in _SCALES:
        count, rest = divmod(rest, size)
        if count:
            # milhão, bilhão e trilhão são masculinos, seja qual for o substantivo contado
            groups.append((count, f"{_below_thousand(count, False)} {one if count == 1 else many}"))
    thousands, rest = divmod(rest, 1000)
    if thousands:
        prefix = "" if thousands == 1 else _below_thousand(thousands, feminine) + " "
        groups.append((thousands, prefix + "mil"))
    if rest:
        groups.append((rest, _below_thousand(rest, feminine)))
    last, text = groups[-1]
    if len(groups) > 1:
        joint = " e " if last < 100 or last % 100 == 0 else " "
        text = " ".join(words for _, words in groups[:-1]) + joint + text
    return f"menos {text}" if value < 0 else text


def ordinal(value: int, *, feminine: bool = False) -> str:
    """Escreve o ordinal de 1 a 999. Fora disso, ValueError."""
    if not 1 <= value <= 999:
        raise ValueError("ordinal fora de 1 a 999")
    places = (
        (_ORDINAL_HUNDREDS, value // 100),
        (_ORDINAL_TENS, value // 10 % 10),
        (_ORDINAL_UNITS, value % 10),
    )
    words = [table[digit] for table, digit in places if digit]
    return " ".join(word[:-1] + "a" if feminine else word for word in words)


def digits(text: str, *, half: bool = False) -> str:
    """Lê algarismo por algarismo. Com half, 6 é "meia", como em telefone."""
    if not re.fullmatch(r"[0-9]+", text):
        raise ValueError("só algarismos podem ser lidos um a um")
    return " ".join("meia" if half and char == "6" else _UNITS[int(char)] for char in text)


def decimal(text: str, *, feminine: bool = False) -> str:
    """Lê um número na escrita brasileira: ponto separa milhar e vírgula separa decimais."""
    match = _DECIMAL.fullmatch(text)
    if match is None:
        raise ValueError("número decimal inválido")
    sign, whole, fraction = match.groups()
    whole = whole.replace(".", "")
    if len(whole) > 15:
        spoken = digits(whole)
    else:
        spoken = cardinal(int(whole), feminine=feminine)
    if sign:
        spoken = f"menos {spoken}"
    if fraction is None:
        return spoken
    if len(fraction) > 3 or fraction[0] == "0":
        return f"{spoken} vírgula {digits(fraction)}"
    return f"{spoken} vírgula {cardinal(int(fraction))}"


def roman(text: str) -> int | None:
    """Valor de um número romano na forma canônica, até 3999. Qualquer outra coisa é None."""
    if not text or _ROMAN.fullmatch(text) is None:
        return None
    values = [_ROMAN_VALUES[char] for char in text]
    following = [*values[1:], 0]
    return sum(-v if v < after else v for v, after in zip(values, following, strict=True))
