"""Conferência de citação: só vale o trecho que existe no texto. Tudo aqui é fictício."""

from __future__ import annotations

import time
import unicodedata

import pytest

from featherbox_kit.quotes import count_quote, find_quote

CONTRACT = (
    "Cláusula 4. O locatário dará aviso prévio\r\nde trinta dias, por escri-\nto, ao locador.\r\n"
    "A multa de R$ 5.000,00 não será devida se houver acordo.\n"
)


def found(source: str, quote: str) -> str | None:
    match = find_quote(source, quote)
    if match is None:
        assert count_quote(source, quote) == 0
        return None
    assert match.text == source[match.start : match.end]
    return match.text


def test_position_cuts_the_original_text():
    assert found(CONTRACT, "aviso prévio de trinta dias") == "aviso prévio\r\nde trinta dias"
    assert found(CONTRACT, "dias, por escrito, ao locador") == "dias, por escri-\nto, ao locador"


@pytest.mark.parametrize(
    "written",
    [
        "escri\ufffeto",
        "escri-\nto",
        "escri-\r\n  to",
        "escri\u00adto",
        "escri\x02to",
        "escri\ufffe\nto",
        "escri\u200bto",
    ],
)
def test_word_split_at_line_end(written):
    source = f"O aviso será dado por {written} ao locador."
    assert found(source, "aviso será dado por escrito") == f"aviso será dado por {written}"


def test_real_hyphen_survives_line_break():
    for source in ("na próxima segunda-\nfeira às nove", "na próxima segunda\ufffefeira às nove"):
        assert found(source, "próxima segunda-feira às nove")


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("ele disse “vou pagar amanhã” — e saiu", 'disse "vou pagar amanhã" - e saiu'),
        ("um copo d’água por  \t pessoa", "copo d'água por pessoa"),
        ("AVISO PRÉVIO DE TRINTA DIAS", "aviso prévio de trinta dias"),
        ("aviso prévio de trinta dias", "“Aviso prévio de trinta dias”"),
        ("aviso prévio de trinta dias úteis", "...aviso prévio de trinta dias…"),
        ("a certiﬁcação do serviço prestado", "certificação do serviço"),
        ("prazo\u00a0de\u202ftrinta dias corridos", "prazo de trinta dias corridos"),
    ],
)
def test_harmless_differences(source, quote):
    assert found(source, quote)
    assert found(unicodedata.normalize("NFD", source), unicodedata.normalize("NFC", quote))
    assert found(unicodedata.normalize("NFC", source), unicodedata.normalize("NFD", quote))


@pytest.mark.parametrize(
    "quote",
    [
        "aviso prévio de sessenta dias",
        "aviso prévio de 30 dias",
        "o locador dará aviso prévio",
        "multa de R$ 6.000,00 não será devida",
        "multa de R$ 5.000,00 será devida",
        "será devida se houver acordo",  # o "não" ficou de fora
        "aviso previo de trinta dias",
        "aviso prévio... por escrito, ao locador",
        "aviso prévio [...] ao locador",
    ],
)
def test_changed_quote_is_refused(quote):
    assert found(CONTRACT, quote) is None


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("haverá multa de R$ 5.000,00 por mês", "haverá multa de R$ 5.000"),
        ("haverá multa de R$ 5 000 por mês", "haverá multa de R$ 5"),
        ("haverá multa de R$ 15.000 por mês", "5.000 por mês de atraso"),
        ("o valor é 1.500 reais por mês", "500 reais por mês"),
        ("o valor é 1 500 reais por mês", "500 reais por mês"),
        ("o saldo é -500 reais neste mês", "500 reais neste mês"),
        ("o preço é US$ 500 por unidade", "$ 500 por unidade"),
        ("os juros serão de 10% ao mês", "os juros serão de 10"),
        ("os juros serão de 10 % ao mês", "os juros serão de 10"),
        ("vence no dia 10/02/2025 sem falta", "vence no dia 10/02"),
        ("vence entre os dias 10–20 do mês", "vence entre os dias 10"),
        ("área total de 10² metros", "a área total de 10"),
        ("o casamento será na capela", "o casa será na capela"),
        ("a festa será no casamento", "a festa será no casa"),
        ("a festa será na casa-forte", "a festa será na casa"),
        ("a festa será de manha\u0303", "a festa será de manha"),
        ("feito sem aviso prévio nenhum", "aviso prévio nenhum"),
        ("quando nem o fiador responde", "o fiador responde"),
    ],
)
def test_quote_cut_in_the_middle_is_refused(source, quote):
    assert found(source, quote) is None


def test_boundaries_accept_punctuation():
    assert found("Prazo: (trinta dias corridos).", "trinta dias corridos")
    assert found("Não. O fiador responde por tudo", "O fiador responde por tudo")
    assert found("o contrato—assinado ontem—vale", "o contrato—assinado ontem")
    assert found("em 2024 foram 12 mil casas", "em 2024 foram 12 mil casas")
    assert found("Vence em 10/02/2025.", "vence em 10/02/2025")


@pytest.mark.parametrize("quote", ["", "   ", "trinta dias", "...", "“”", "- - - - - - - - - -"])
def test_short_quote_is_refused(quote):
    assert found(CONTRACT + quote, quote) is None


def test_empty_source():
    assert found("", "aviso prévio de trinta dias") is None


def test_nearest_of_repeated_quotes():
    text = "o prazo é de trinta dias. " * 3
    quote = "prazo é de trinta dias"
    assert count_quote(text, quote) == 3
    starts = [find_quote(text, quote, near=near).start for near in (0, 30, 10_000)]
    assert starts == [2, 28, 54]


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("a" * 2_000_000, "a" * 1_000_000),
        ("a " * 1_000_000, "a " * 500_000),
        ("a" * 2_000_000, "a" * 500_000 + "b"),
        ("ab" * 1_000_000, "b" + "ab" * 500_000),
        ("-\n" * 1_000_000, "palavra que não existe"),
        ("a-" + " " * 2_000_000, "palavra que não existe"),
        ("- " * 1_000_000 + "aviso prévio de trinta dias", "aviso prévio de trinta dias"),
    ],
    ids=["letra", "palavra", "quase", "alternado", "hifens", "espaços", "fim"],
)
def test_hostile_text_takes_linear_time(source, quote):
    started = time.perf_counter()
    find_quote(source, quote)
    count_quote(source, quote)
    # Folgado para máquina ocupada; com custo quadrático seriam horas.
    assert time.perf_counter() - started < 60
