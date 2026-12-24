"""Quais mudanças pedem conferência. Só texto fictício."""

import re

import pytest

from featherbox_kit import textdiff

from .. import risk


def risks(before, after):
    return risk.review(before, after, textdiff.diff(before, after))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("a rnesa da sala", "a mesa da sala"),
        ("o docurnento assinado", "o documento assinado"),
        ("a reuniao comeca cedo", "a reunião começa cedo"),
        ("nao houve falta", "não houve falta"),
        ("de ntro da caixa", "dentro da caixa"),
        ("Atencao ao aviso", "Atenção ao aviso"),
        ("Pagarnento feito", "Pagamento feito"),
        ("DESCRICAO do item", "DESCRIÇÃO do item"),
        ("o pagamcnto foi feito", "o pagamento foi feito"),
        ("sala limpa , pronta", "sala limpa, pronta"),
        ("o prazo é 10", "o prazo é 10."),
        ("total de 10\nitens novos", "total de 10.\nitens novos"),
        ("rua larga  e longa", "rua larga e longa"),
        ("Total pago", "total pago"),
    ],
)
def test_reading_mistakes_are_ordinary(before, after):
    assert textdiff.diff(before, after) and risks(before, after) == {}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("total 1.250,90", "total 1.250,00"),
        ("em 2027", "em 2021"),
        ("total 1O5", "total 105"),
        ("sala O", "sala 0"),
        ("restam 3 vagas", "restam vagas"),
        ("restam vagas", "restam 3 vagas"),
        ("restam três vagas", "restam seis vagas"),
        ("dia 5 de maio", "dia 5 de março"),
        ("na segunda", "na sexta"),
        ("R$ 50", "50"),
        ("juros de 5%", "juros de 5"),
        ("saldo -50", "saldo 50"),
        ("saldo (50)", "saldo 50"),
        ("venda 10/02", "venda 10-02"),
        ("valor ,50", "valor 50"),
        ("valores 10 20", "valores 10, 20"),
        ("valores 10 20", "valores 10\n20"),
        ("1 250,00", "1250,00"),
        ("peso 10 kg", "peso 10 g"),
        ("peso 10kg", "peso 10g"),
        ("lote AB-12", "lote AC-12"),
        ("lote 12-A", "lote 12-B"),
        ("área de 5 m²", "área de 5 m"),
        ("cota ½", "cota"),
        ("cem reais", "mil reais"),
    ],
)
def test_numbers_dates_values_and_codes_wait(before, after):
    assert risk.NUMBER in risks(before, after).values()


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        ("para Arnanda assinar", "para Amanda assinar", risk.NAME),
        ("Jose Lima", "José Lima", risk.NAME),
        ("Ana e Bia", "Bia e Ana", risk.NAME),
        ("lote XKPTZ", "lote XKPTY", risk.NAME),
        ("Rita Nascirnento", "Rita Nascimento", risk.NAME),
        ("Conceicao mora aqui", "Conceição mora aqui", risk.NAME),
        ("veja www.loja.com", "veja www.lojas.com", risk.ADDRESS),
        ("ana@exemplo.com", "ane@exemplo.com", risk.ADDRESS),
        ("não pode entrar", "pode entrar", risk.NEGATION),
        ("produto tóxico", "produto atóxico", risk.NEGATION),
        ("o credor paga", "o devedor paga", risk.SWAPS),
        ("minha casa nova", "minha caso nova", risk.SWAPS),
        ("a multa vale sempre aqui", "a multa vale aqui", risk.DELETES),
        ("a multa vale aqui", "a multa vale sempre aqui", risk.ADDS),
    ],
)
def test_names_and_meaning_wait(before, after, reason):
    assert reason in risks(before, after).values()


def test_what_enters_alone_never_changes_a_number():
    """Trocas embaralhadas: sem as de conferir, a sequência de números é a do original."""
    import random

    words = "total 10 R$ 1.250,90 - , . ( ) a rnesa 12/03 -5 kg % O 0 l 1 dc Ana nao\n AB-12".split(
        " "
    )
    rng = random.Random(7)
    number = re.compile(r"\d+(?:[.,/:-]\d+)*")
    for _ in range(3000):
        old = [rng.choice(words) for _ in range(rng.randint(3, 12))]
        new = [rng.choice(words) if rng.random() < 0.25 else word for word in old]
        before = rng.choice(["", " "]).join(old)
        after = rng.choice(["", " "]).join(new)
        edits = textdiff.diff(before, after)
        found = risk.review(before, after, edits)
        safe = textdiff.apply(before, [e for i, e in enumerate(edits) if i not in found])
        assert risk.numbers(safe) == risk.numbers(before), (before, after, safe)
        assert number.findall(safe) == number.findall(before), (before, after, safe)
