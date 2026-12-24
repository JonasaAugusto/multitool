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


def digits(text: str, *, half: bool = False) -> str:
    """Lê algarismo por algarismo. Com half, 6 é "meia", como em telefone."""
    if not re.fullmatch(r"[0-9]+", text):
        raise ValueError("só algarismos podem ser lidos um a um")
    return " ".join("meia" if half and char == "6" else _UNITS[int(char)] for char in text)
