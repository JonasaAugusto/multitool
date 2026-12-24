import pytest

from ..numerals import cardinal, decimal, digits, ordinal, roman


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "zero"),
        (16, "dezesseis"),
        (21, "vinte e um"),
        (100, "cem"),
        (101, "cento e um"),
        (1000, "mil"),
        (1001, "mil e um"),
        (1100, "mil e cem"),
        (1200, "mil e duzentos"),
        (1250, "mil duzentos e cinquenta"),
        (21000, "vinte e um mil"),
        (100000, "cem mil"),
        (1000000, "um milhão"),
        (1000001, "um milhão e um"),
        (1001000, "um milhão e mil"),
        (1200000, "um milhão e duzentos mil"),
        (2345678, "dois milhões trezentos e quarenta e cinco mil seiscentos e setenta e oito"),
        (10**9, "um bilhão"),
        (2 * 10**12, "dois trilhões"),
        (-3, "menos três"),
    ],
)
def test_cardinal(value, expected):
    assert cardinal(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, "uma"),
        (2, "duas"),
        (21, "vinte e uma"),
        (100, "cem"),
        (101, "cento e uma"),
        (200, "duzentas"),
        (500, "quinhentas"),
        (2000, "duas mil"),
        (2000000, "dois milhões"),
        (2000002, "dois milhões e duas"),
    ],
)
def test_cardinal_feminine(value, expected):
    assert cardinal(value, feminine=True) == expected


def test_cardinal_limits():
    assert cardinal(10**15 - 1).startswith("novecentos e noventa e nove trilhões")
    for value in (10**15, -(10**15)):
        with pytest.raises(ValueError):
            cardinal(value)


def test_cardinal_never_repeats():
    for feminine in (False, True):
        spoken = {cardinal(value, feminine=feminine) for value in range(10000)}
        assert len(spoken) == 10000


def test_digits():
    assert digits("0136") == "zero um três seis"
    assert digits("0136", half=True) == "zero um três meia"
    for text in ("", "1a", "٣"):
        with pytest.raises(ValueError):
            digits(text)


@pytest.mark.parametrize(
    ("value", "feminine", "expected"),
    [
        (1, False, "primeiro"),
        (10, False, "décimo"),
        (21, True, "vigésima primeira"),
        (100, False, "centésimo"),
        (999, False, "noningentésimo nonagésimo nono"),
    ],
)
def test_ordinal(value, feminine, expected):
    assert ordinal(value, feminine=feminine) == expected


@pytest.mark.parametrize("value", [-1, 0, 1000])
def test_ordinal_limits(value):
    with pytest.raises(ValueError):
        ordinal(value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12", "doze"),
        ("12,5", "doze vírgula cinco"),
        ("0,05", "zero vírgula zero cinco"),
        ("3,14", "três vírgula catorze"),
        ("3,999", "três vírgula novecentos e noventa e nove"),
        ("3,1415", "três vírgula um quatro um cinco"),
        ("2,0", "dois vírgula zero"),
        ("-0,5", "menos zero vírgula cinco"),
        ("1.250,5", "mil duzentos e cinquenta vírgula cinco"),
        ("1" * 16, " ".join(["um"] * 16)),
    ],
)
def test_decimal(text, expected):
    assert decimal(text) == expected


def test_decimal_feminine():
    assert decimal("2,5", feminine=True) == "duas vírgula cinco"


@pytest.mark.parametrize("text", ["", ",5", "1,", "1.25", "1.2505", "0.500", "1,2,3", "dez"])
def test_decimal_invalid(text):
    with pytest.raises(ValueError):
        decimal(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("XXI", 21), ("IV", 4), ("MCMXCIX", 1999), ("MMMCMXCIX", 3999), ("I", 1)],
)
def test_roman(text, expected):
    assert roman(text) == expected


@pytest.mark.parametrize("text", ["", "IIII", "VX", "IC", "MMMM", "xxi", "MIL", "A"])
def test_roman_invalid(text):
    assert roman(text) is None
