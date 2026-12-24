import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from ..logic import TokenError
from ..prices import PriceTable, Usage, estimate_cost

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


def test_custo_do_deepseek_com_cache_nas_duas_faixas(table):
    usage = Usage(1_000_000, cached=400_000, output=100_000)
    off_peak, peak = estimate_cost(table, "deepseek-flash", usage)
    # 600 mil x 0,15 + 400 mil x 0,003 + 100 mil x 0,60
    assert (off_peak.band, off_peak.total) == ("fora_do_pico", D("0.1512"))
    assert off_peak.parts == {
        "input": D("0.09"),
        "cache_read": D("0.0012"),
        "cache_write": 0,
        "output": D("0.06"),
    }
    assert (peak.band, peak.total) == ("pico", D("0.3024"))


@pytest.mark.parametrize(
    ("model", "tokens", "total"),
    [
        ("openai/gpt-6.2-sol", 272_000, "0.554"),  # 0,544 + 0,01
        ("openai/gpt-6.2-sol", 272_001, "1.103004"),  # 1,088004 + 0,015
        ("anthropic/claude-haiku-5-5", 100_000, "0.0105"),
        ("anthropic/claude-haiku-5-5", 100_001, "0.0525005"),
        ("anthropic/claude-opus-5-6", 1_000_000, "4.02"),
    ],
)
def test_faixa_pelo_tamanho_vale_para_a_chamada_inteira(table, model, tokens, total):
    (cost,) = estimate_cost(table, model, Usage(tokens, output=1000))
    assert cost.total == D(total)


def test_cache_gravado(table):
    (cost,) = estimate_cost(table, "claude-opus-5-6", Usage(3_000_000, 1_000_000, 1_000_000))
    assert cost.total == D("9.20")  # 4 + 0,20 + 5


@pytest.mark.parametrize("model", ["claude-opus-9", "deepseek-flash-x", "openai/gpt-6"])
def test_preco_desconhecido_nao_vira_custo(table, model):
    assert estimate_cost(table, model, Usage(1000)) == []


def test_cache_sem_preco_e_erro_e_nao_zero(table):
    with pytest.raises(TokenError, match="cache gravado de google/gemini-helium é desconhecido"):
        estimate_cost(table, "gemini-helium", Usage(1000, cache_written=10))


@pytest.mark.parametrize("args", [(-1,), (1.5,), (True,), (10, 6, 5), (10**13,), (1, 0, 0, -1)])
def test_uso_invalido(args):
    with pytest.raises(TokenError):
        Usage(*args)


def reload(table):
    """Passa pelo JSON, como acontece ao salvar."""
    return PriceTable.load(json.loads(json.dumps(table.to_dict())))


def rows(table):
    return {model: table.prices(model) for model in table.models()}


def test_sem_mudanca_nao_ha_o_que_salvar(table):
    assert table.to_dict()["precos"] == []
    assert rows(reload(table)) == rows(table)


def test_editar_salvar_e_restaurar(table):
    price = replace(table.prices("gpt-6.2-sol")[1], input=D("3.10"), cache_write=None)
    edited = table.edited(price)
    low, high = edited.prices("gpt-6.2-sol")
    assert low == table.prices("gpt-6.2-sol")[0]
    assert (high.input, str(high.input), high.cache_write) == (D("3.10"), "3.10", None)
    assert (high.origin, high.source) == ("editado", "informado por você")
    assert high.checked == date.today()
    assert {row["modelo"] for row in edited.to_dict()["precos"]} == {"openai/gpt-6.2-sol"}

    again = reload(edited)
    assert rows(again) == rows(edited) and again.notices == ()
    assert str(again.prices("gpt-6.2-sol")[1].input) == "3.10"
    assert rows(again.restored("gpt-6.2-sol")) == rows(table)
    assert rows(table) == rows(PriceTable.load())  # a original não muda


def test_modelo_novo_do_usuario(table):
    price = replace(table.prices("gpt-4o")[0], model="local/meu", label="Meu", input=D(0))
    edited = reload(table.edited(price))
    assert edited.prices("meu")[0].input == 0
    assert rows(edited.restored("local/meu")) == rows(table)
    # O mesmo nome em dois provedores deixa de ser único.
    twice = table.edited(replace(price, model="outro/gpt-4o"))
    assert twice.resolve("gpt-4o") is None and twice.resolve("openai/gpt-4o") == "openai/gpt-4o"


@pytest.mark.parametrize(
    "change", [{"band": "pico"}, {"model": "novo/modelo", "above": 10}, {"model": "deepseek/x y"}]
)
def test_edicao_que_deixaria_a_conta_ambigua(table, change):
    price = table.prices("gpt-4o")[0]
    with pytest.raises(TokenError):
        table.edited(replace(price, **change))


@pytest.mark.parametrize(
    "saved",
    [
        [1],
        "texto",
        {"versao": 99, "precos": []},
        {"versao": 1, "precos": "x"},
        {"versao": 1, "precos": [None, {"modelo": 3}, {"modelo": "a\nb/c"}]},
        {"versao": 1, "precos": [{"modelo": "openai/gpt-4o"}]},
        {"versao": 1, "precos": [{"modelo": "openai/gpt-4o", "origem": "embutido"}]},
    ],
)
def test_salvo_invalido_e_ignorado_com_aviso(table, saved):
    loaded = PriceTable.load(saved)
    assert rows(loaded) == rows(table) and len(loaded.notices) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"entrada": "-1"},
        {"entrada": "NaN"},
        {"entrada": "abc"},
        {"entrada": None},
        {"entrada": [1]},
        {"saida": "1e9"},
        {"conferido_em": "ontem"},
        {"faixa": []},
        {"acima_de": 5},
        {"acima_de": "0"},
    ],
)
def test_linha_salva_invalida_nao_derruba_as_outras(table, change):
    edited = table.edited(replace(table.prices("gpt-4o")[0], input=D(9)))
    edited = edited.edited(replace(table.prices("claude-opus-5-6")[0], input=D(7)))
    saved = edited.to_dict()
    next(r for r in saved["precos"] if r["modelo"] == "openai/gpt-4o").update(change)
    loaded = PriceTable.load(saved)
    assert loaded.prices("gpt-4o") == table.prices("gpt-4o")
    assert loaded.prices("claude-opus-5-6")[0].input == 7
    assert loaded.notices == ("O preço salvo de openai/gpt-4o é inválido e foi ignorado.",)


def test_embutido_mais_novo_vence_a_atualizacao_antiga_mas_nao_a_edicao(table):
    low, high = table.prices("gpt-6.2-sol")
    old = {"origin": "atualizado", "source": "models.dev", "checked": date(2026, 12, 1)}
    mixed = PriceTable(
        {"openai/gpt-6.2-sol": (replace(low, input=D(1), **old), replace(high, **old))}
    ).edited(replace(high, input=D(5)))
    loaded_low, loaded_high = reload(mixed).prices("gpt-6.2-sol")
    assert loaded_low == low
    assert (loaded_high.origin, loaded_high.input) == ("editado", 5)
