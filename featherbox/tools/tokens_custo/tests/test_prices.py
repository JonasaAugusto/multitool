from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from ..logic import TokenError
from ..prices import PriceTable

D = Decimal
SOURCES = {
    "deepseek": "https://api-docs.deepseek.com/",
    "anthropic": "https://platform.claude.com/",
    "openai": "https://developers.openai.com/",
    "google": "https://aistudio.google.com/",
}


@pytest.fixture
def table():
    return PriceTable.load()


def test_tabela_embutida_tem_fonte_oficial_e_data(table):
    assert len(table.models()) == 14
    prices = [p for model in table.models() for p in table.prices(model)]
    assert len(prices) == 21
    for price in prices:
        assert price.source.startswith(SOURCES[price.model.partition("/")[0]])
        assert price.checked == date(2026, 12, 24) and price.origin == "embutido"
        assert price.input > 0 and price.output > 0


def test_ausente_no_arquivo_e_desconhecido_e_nao_zero(table):
    for price in table.prices("google/gemini-helium") + table.prices("deepseek-flash"):
        assert price.cache_write is None and price.cache_read > 0


def test_modelo_so_casa_se_identico_e_unico(table):
    assert table.resolve("deepseek-flash") == "deepseek/deepseek-flash"
    for model in ("claude-opus-9", "deepseek-flash-x", "openai/deepseek-flash", "", "deepseek/"):
        assert table.resolve(model) is None and table.prices(model) == []


@pytest.mark.parametrize(
    "change",
    [
        {"input": D("-1")},
        {"input": D("-0")},
        {"output": D("NaN")},
        {"output": D("Infinity")},
        {"cache_read": D("10000.01")},
        {"cache_write": 1.5},
        {"input": None},
        {"input": D("1e-30")},
        {"band": "noite"},
        {"above": -1},
        {"above": True},
        {"source": ""},
        {"checked": "2026-12-24"},
        {"model": "sem-provedor"},
        {"origin": "outro"},
    ],
)
def test_preco_invalido_e_recusado(table, change):
    with pytest.raises(TokenError):
        replace(table.prices("gpt-4o")[0], **change)
