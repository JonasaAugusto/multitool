import pytest

from ..rules import apply, scan
from ..values import RULES


def read(text):
    return apply(text, scan(text, RULES))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("R$ 1.250,50", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$ 1.250,90", "mil duzentos e cinquenta reais e noventa centavos"),
        ("R$1.250,5", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$\u00a01.250,50", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$ 1", "um real"),
        ("R$ 0", "zero reais"),
        ("R$ 2,00", "dois reais"),
        ("R$ 0,01", "um centavo"),
        ("R$ 1.000.000,00", "um milhão de reais"),
        ("R$ 1.000.200", "um milhão e duzentos reais"),
        ("R$ 12 mil", "doze mil reais"),
        ("R$ 1 mil", "mil reais"),
        ("R$ 1 milhão", "um milhão de reais"),
        ("R$ 2,5 milhões", "dois vírgula cinco milhões de reais"),
        ("R$ 3 mi", "três milhões de reais"),
        ("R$ 5k", "cinco mil reais"),
        ("-R$ 30", "menos trinta reais"),
        ("R$ -30", "menos trinta reais"),
        ("US$ 10", "dez dólares"),
        ("€ 5,20", "cinco euros e vinte centavos"),
        ("10 €", "dez euros"),
        ("£ 2", "duas libras"),
        ("R$ 5,899", "cinco vírgula oitocentos e noventa e nove reais"),
        ("Custa R$ 10.", "Custa dez reais."),
        ("Custa R$ 10, à vista", "Custa dez reais, à vista"),
        ("R$", "R$"),
        ("R$ a combinar", "R$ a combinar"),
    ],
)
def test_money(text, expected):
    assert read(text) == expected


def test_change_keeps_position_and_original():
    text = "Pagou R$ 2,00 ontem"
    (change,) = scan(text, RULES)
    assert (change.kind, change.before, change.after) == ("dinheiro", "R$ 2,00", "dois reais")
    assert text[change.start : change.end] == "R$ 2,00"
