import pytest

from ..numerals import cardinal, digits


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
