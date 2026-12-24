"""Máscara reversível e prévia do envio. Todos os dados daqui são fictícios."""

from __future__ import annotations

import time

import pytest

from featherbox_kit.outgoing import Span, personal_spans

UUID4 = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
PIX_CODE = "00020126580014BR.GOV.BCB.PIX0136" + UUID4 + "5204000053039865802BR5903ANA6304A1B2"


def found(text: str) -> list[tuple[str, str]]:
    return [(span.kind, text[span.start : span.end]) for span in personal_spans(text)]


# -- dados pessoais ------------------------------------------------------------
@pytest.mark.parametrize(
    "kind,value",
    [
        ("CPF", "529.982.247-25"),
        ("CPF", "52998224725"),
        ("CPF", "529 982 247 25"),
        ("CPF", "529.982.247/25"),
        ("CPF", "529.982.247‑25"),  # hífen que não quebra linha
        ("CPF", "529982247-25"),
        ("CPF", "123.456.789-00"),  # com a pontuação, vale mesmo com o dígito errado
        ("CNPJ", "11.222.333/0001-81"),
        ("CNPJ", "11222333000181"),
        ("CNPJ", "11.222.333/0001-00"),
        ("CNPJ", "12.ABC.345/01DE-35"),
        ("CNPJ", "12ABC34501DE35"),
        ("EMAIL", "ana.souza+loja@exemplo.com.br"),
        ("EMAIL", "joão@correio.exemplo"),
        ("EMAIL", "ana%40exemplo.com"),
        ("EMAIL", "a" * 90 + "@exemplo.com"),
        ("TELEFONE", "(11) 98765-4321"),
        ("TELEFONE", "+55 11 98765-4321"),
        ("TELEFONE", "+5511987654321"),
        ("TELEFONE", "11987654321"),
        ("TELEFONE", "11 9 8765 4321"),
        ("TELEFONE", "(011) 3456-7890"),
        ("TELEFONE", "(11)3456-7890"),
        ("TELEFONE", "98765-4321"),
        ("CEP", "01310-100"),
        ("CEP", "01.310-100"),
        ("CARTAO", "4111 1111 1111 1111"),
        ("CARTAO", "4111-1111-1111-1111"),
        ("CARTAO", "4111111111111111"),
        ("CARTAO", "3782 822463 10005"),
        ("PIX", UUID4),
        ("PIX", UUID4.upper()),
        ("PIX", PIX_CODE),
    ],
)
def test_finds_brazilian_formats(kind, value):
    for before, after in (
        ("", ""),
        ("🎉 é ", " fim"),
        ('{"', '": 1}'),  # chave de dicionário
        ("[('", "', 2)]"),
        ("linha\r\n", "\r\n"),
        ("(", ")."),
    ):
        assert found(before + value + after) == [(kind, value)]


def test_zip_code_without_hyphen_needs_the_word():
    assert found("CEP: 01310100") == [("CEP", "01310100")]
    assert found("lote 01310100") == []


def test_number_before_the_data_does_not_hide_it():
    assert found("item 1234 4111 1111 1111 1111") == [("CARTAO", "4111 1111 1111 1111")]
    assert found("12 529 982 247 25") == [("CPF", "529 982 247 25")]


def test_invisible_character_does_not_hide_the_data():
    assert found("529.982\u200b.247-25") == [("CPF", "529.982\u200b.247-25")]
    assert found("ana@\u00adexemplo.com") == [("EMAIL", "ana@\u00adexemplo.com")]


def test_escaped_line_break_is_not_part_of_the_email():
    assert found(r"oi\nana@exemplo.com") == [("EMAIL", "ana@exemplo.com")]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "123.456",
        "2026-12-23",
        "2026-12-23 10:30:00",
        "20261223103000",
        "versão 1.2.3.4",
        "pedido 48213",
        "R$ 1.234.567,89",
        "4111 1111 1111 1112",
        "12345678900",
        "11222333000180",
        "0000 0000 0000 0000",
        "lodash@4.17.21",
        "@app.route e @ana",
        "123e4567-e89b-12d3-a456-426614174000",
        "3f786850e387550fdab836ed7e6dc881de23001b",
        "em uma boa casa 12",
        "palavras comuns escritas em linha reta 12",
    ],
)
def test_common_numbers_are_left_alone(text):
    assert found(text) == []


ADVERSE = [
    "a", "1", "1 ", "11", "9", "a@", "@a.", "a.", "a@a.a", "%40", "000201", "000201 6304", "cep",
    "cep ", "529.982.247-25 ", "ana@exemplo.com ", "(11) ", "+55", "1-", "4111 ", "\u200b",
    "1\u200b", "a1-", "ab ", UUID4, "3f2b8c1e-",
]  # fmt: skip


@pytest.mark.parametrize("piece", ADVERSE)
def test_personal_data_search_is_fast_with_adverse_text(piece):
    text = (piece * 100_000)[:100_000]
    begin = time.perf_counter()
    personal_spans(text)
    assert time.perf_counter() - begin < 2


def test_spans_are_in_order_and_do_not_cross():
    text = "ana@exemplo.com 529.982.247-25 (11) 98765-4321"
    assert personal_spans(text) == [
        Span(0, 15, "EMAIL"),
        Span(16, 30, "CPF"),
        Span(31, 46, "TELEFONE"),
    ]
