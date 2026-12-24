"""Teto de custo: preços conferidos na documentação da DeepSeek em 24/12/2026."""

from __future__ import annotations

from decimal import Decimal

import pytest

from featherbox.tools.tokens_custo.prices import PriceTable
from featherbox_kit import ai_cost
from featherbox_kit.ai import Usage
from featherbox_kit.ai_cost import ceiling, describe, estimate_tokens
from featherbox_kit.deepseek import DeepSeekModel

USAGE = Usage(1_000_000, 100_000, 1_100_000)
NOTE = "(preço de pico da DeepSeek em 24/12/2026)"


@pytest.mark.parametrize(
    "model,expected", [("deepseek-flash", "0.42"), ("deepseek-v4-pro", "1.716")]
)
def test_ceiling(model, expected):
    assert ceiling(model, USAGE) == Decimal(expected)


def test_every_model_of_the_client_has_a_price():
    assert all(ceiling(model, USAGE) for model in DeepSeekModel)


def test_the_prices_are_the_ones_shown_by_tokens_custo():
    """As duas telas leem a mesma tabela: o teto é sempre o preço de pico mostrado lá."""
    table = PriceTable.load()
    shown = [name for name in table.models() if name.startswith("deepseek/")]
    assert shown == [f"deepseek/{model}" for model in ai_cost.DEEPSEEK]
    for model in ai_cost.DEEPSEEK:
        prices = {price.band: price for price in table.prices(model)}
        assert set(prices) == {"pico", "fora_do_pico"}
        peak = prices["pico"]
        assert ceiling(model, Usage(1_000_000, 1_000_000)) == peak.input + peak.output
        assert (peak.source, peak.checked) == (ai_cost.SOURCE, ai_cost.CHECKED)


@pytest.mark.parametrize("model", ["deepseek-flash-x", "outro", "", "deepseek", None])
def test_unknown_model_has_no_cost_instead_of_zero(model):
    assert ceiling(model, USAGE) is None
    assert describe(model, USAGE) == ""


@pytest.mark.parametrize("usage", [Usage(), Usage(0, 50, 50), Usage(0, 0, 90)])
def test_unknown_usage_has_no_cost_instead_of_zero(usage):
    assert ceiling("deepseek-flash", usage) is None
    assert describe("deepseek-flash", usage) == ""


def test_tokens_only_in_the_total_are_charged_as_output():
    assert ceiling("deepseek-flash", Usage(1_000_000, 0, 1_100_000)) == Decimal("0.42")


@pytest.mark.parametrize(
    "usage,value",
    [
        (Usage(10, 5, 15), "menos de US$ 0,0001"),
        (Usage(1_000, 0, 1_000), "até US$ 0,0003"),
        (Usage(1_000, 1, 1_001), "até US$ 0,0004"),  # sempre para cima
        (Usage(10**10, 0, 10**10), "até US$ 3.000,0000"),
    ],
)
def test_describe(usage, value):
    assert describe("deepseek-flash", usage) == f"Custo: {value} {NOTE}"


@pytest.mark.parametrize("text,tokens", [("", 0), ("a", 1), ("a" * 10, 6), ("é" * 11, 7)])
def test_estimate_rounds_up(text, tokens):
    assert estimate_tokens(text) == tokens


def test_source_is_the_official_page():
    assert ai_cost.SOURCE.startswith("https://api-docs.deepseek.com/")
