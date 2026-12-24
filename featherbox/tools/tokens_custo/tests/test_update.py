import asyncio
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from featherbox_kit.net import NetError

from .. import prices
from ..logic import TokenError
from ..prices import PriceTable, Usage, estimate_cost, fetch_updates

D = Decimal
TODAY = date(2027, 1, 5)
TEXT = {"input": ["text", "image"], "output": ["text"]}


def item(cost, name="Modelo", modalities=TEXT):
    return {"name": name, "modalities": modalities, "cost": cost}


def answer(**providers):
    return {name: {"models": models} for name, models in providers.items()}


def update(table, data, **options):
    calls = []

    async def fetch(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(data=data if isinstance(data, bytes) else json.dumps(data).encode())

    result = asyncio.run(fetch_updates(table, fetch=fetch, today=TODAY, **options))
    assert calls == [
        (
            ("https://models.dev/api.json",),
            {"max_bytes": 20 * 1024 * 1024, "accept": "application/json"},
        )
    ]
    return result


@pytest.fixture
def table():
    return PriceTable.load()


def test_troca_acrescenta_e_mantem(table):
    data = answer(
        openai={
            "gpt-4o": item({"input": 3, "output": 12.5, "cache_read": 1.5}, "GPT-4o"),
            "gpt-novo": item({"input": 0.1, "output": 0.7}, "GPT\u202e\n Novo"),
        },
        outro={"x": item({"input": 1, "output": 1})},
    )
    result = update(table, data)
    (price,) = result.table.prices("gpt-4o")
    assert (price.input, price.output, price.cache_read) == (3, D("12.5"), D("1.5"))
    assert (price.source, price.checked, price.origin) == ("models.dev", TODAY, "atualizado")
    assert "não é a página oficial" in price.note
    (new,) = result.table.prices("openai/gpt-novo")
    assert (new.label, new.input, new.cache_read) == ("GPT Novo", D("0.1"), None)
    assert result.table.prices("claude-opus-5-6") == table.prices("claude-opus-5-6")
    assert len(result.table.models()) == 15
    assert result.changes == (
        "openai/gpt-4o: entrada 2,5, cache lido 1,25, cache gravado desconhecido, saída 10 → "
        "entrada 3, cache lido 1,5, cache gravado desconhecido, saída 12,5",
        "openai/gpt-novo: sem preço → "
        "entrada 0,1, cache lido desconhecido, cache gravado desconhecido, saída 0,7",
    )
    # A proposta sobrevive ao salvamento, e a tabela original não muda.
    saved = json.loads(json.dumps(result.table.to_dict()))
    assert PriceTable.load(saved).prices("gpt-4o") == [price]
    assert table.to_dict()["precos"] == []


def test_pico_do_deepseek_continua_o_embutido(table):
    cost = {"input": 0.2, "output": 0.6, "cache_read": 0.003}
    result = update(table, answer(deepseek={"deepseek-flash": item(cost)}))
    off_peak, peak = result.table.prices("deepseek-flash")
    assert (off_peak.input, off_peak.checked, off_peak.origin) == (D("0.2"), TODAY, "atualizado")
    assert peak == table.prices("deepseek-flash")[1]
    assert "Pico: das 01:00" in off_peak.note
    (change,) = result.changes
    assert change.startswith("deepseek/deepseek-flash (fora do pico): entrada 0,15,")


def test_preco_igual_ao_embutido_continua_oficial(table):
    cost = {"input": 0.15, "output": 0.6, "cache_read": 0.003}
    result = update(table, answer(deepseek={"deepseek-flash": item(cost, "Outro nome")}))
    assert result.changes == ()
    assert result.table.prices("deepseek-flash") == table.prices("deepseek-flash")
    assert result.table.to_dict()["precos"] == []


def test_so_a_faixa_que_mudou_deixa_de_ser_oficial(table):
    low, high = table.prices("gpt-6.2-sol")
    tier = {"input": 4, "output": 15, "cache_read": 0.2, "cache_write": 5}
    tier["tier"] = {"type": "context", "size": 272000}
    cost = {"input": 3, "output": 10, "cache_read": 0.1, "cache_write": 2.5, "tiers": [tier]}
    result = update(table, answer(openai={"gpt-6.2-sol": item(cost)}))
    changed, same = result.table.prices("gpt-6.2-sol")
    assert (changed.input, changed.origin, changed.checked) == (3, "atualizado", TODAY)
    assert same == high and len(result.changes) == 1
    saved = json.loads(json.dumps(result.table.to_dict()))
    assert PriceTable.load(saved).prices("gpt-6.2-sol") == [changed, high]
    # Se a lista volta ao valor oficial, a fonte oficial volta junto.
    cost["input"] = 2
    back = update(result.table, answer(openai={"gpt-6.2-sol": item(cost)}))
    assert back.table.prices("gpt-6.2-sol") == [low, high] and len(back.changes) == 1


def test_deepseek_novo_nao_finge_ter_preco_unico(table):
    result = update(table, answer(deepseek={"deepseek-v9": item({"input": 1, "output": 2})}))
    (cost,) = estimate_cost(result.table, "deepseek-v9", Usage(1000))
    assert cost.band == "fora_do_pico" and "pico deste modelo é desconhecido" in cost.price.note


def test_preco_editado_e_mantido(table):
    edited = table.edited(replace(table.prices("gpt-6.2-sol")[1], input=D("3.10")))
    tier = {"input": 9, "output": 9, "tier": {"type": "context", "size": 272000}}
    data = answer(openai={"gpt-6.2-sol": item({"input": 5, "output": 6, "tiers": [tier]})})
    result = update(edited, data)
    low, high = result.table.prices("gpt-6.2-sol")
    assert low.input == 5 and high == edited.prices("gpt-6.2-sol")[1]
    assert len(result.changes) == 1 and "acima de" not in result.changes[0]


def test_modelo_do_usuario_com_outras_faixas_fica_como_esta(table):
    price = replace(table.prices("gpt-4o")[0], model="deepseek/deepseek-v9")
    edited = table.edited(price)
    result = update(edited, answer(deepseek={"deepseek-v9": item({"input": 1, "output": 2})}))
    assert result.table.prices("deepseek-v9") == edited.prices("deepseek-v9")
    assert result.changes == ()


def test_faixas_por_tamanho(table):
    tier = {"input": 4, "output": 8, "tier": {"type": "context", "size": 200000}}
    cost = {"input": 2, "output": 6, "tiers": [tier], "context_over_200k": {}}
    result = update(table, answer(google={"gemini-novo": item(cost)}))
    assert [(p.above, p.input) for p in result.table.prices("gemini-novo")] == [(0, 2), (200000, 4)]


BAD = {
    "sem-cost": {"name": "x", "modalities": TEXT},
    "negativo": item({"input": -1, "output": 1}),
    "texto": item({"input": "1", "output": 1}),
    "nan": item({"input": float("nan"), "output": 1}),
    "infinito": item({"input": 1, "output": float("inf")}),
    "logico": item({"input": True, "output": 1}),
    "nulo": item({"input": None, "output": 1}),
    "zerado": item({"input": 1, "output": 0}),
    "absurdo": item({"input": 1, "output": 10001}),
    "cache-ruim": item({"input": 1, "output": 1, "cache_read": "x"}),
    "imagem": item({"input": 1, "output": 1}, modalities={"input": ["text"], "output": ["image"]}),
    "sem-limite": item({"input": 1, "output": 1, "context_over_200k": {"input": 2}}),
    "faixa-ruim": item({"input": 1, "output": 1, "tiers": [{"tier": {"type": "hora", "size": 1}}]}),
    "faixa-sem-saida": item(
        {"input": 1, "output": 1, "tiers": [{"input": 2, "tier": {"type": "context", "size": 9}}]}
    ),
    "id com espaço": item({"input": 1, "output": 1}),
    "lista": [],
}


@pytest.mark.parametrize("name", BAD)
def test_item_estranho_e_ignorado(table, name):
    good = item({"input": 1, "output": 1})
    result = update(table, answer(openai={name: BAD[name], "bom": good}))
    assert set(result.table.models()) - set(table.models()) == {"openai/bom"}
    with pytest.raises(TokenError, match="nenhum preço confiável"):
        update(table, answer(openai={name: BAD[name]}))


@pytest.mark.parametrize(
    "data",
    [b"", b"<html>", b"\xff\xfe\x00", b"[" * 100_000, [], {}, {"openai": 1}, answer(openai=[])],
)
def test_resposta_inutil(table, data):
    with pytest.raises(TokenError):
        update(table, data)


@pytest.mark.parametrize("size", [b"1e999999999", b"1.5", b"0", b"-1", b"NaN"])
def test_limite_de_faixa_absurdo(table, size):
    tier = {"input": 1, "output": 1, "tier": {"type": "context", "size": "TAMANHO"}}
    data = json.dumps(answer(openai={"x": item({"input": 1, "output": 1, "tiers": [tier]})}))
    with pytest.raises(TokenError, match="nenhum preço confiável"):
        update(table, data.encode().replace(b'"TAMANHO"', size))


def test_limite_de_modelos(table):
    many = {f"m{i}": item({"input": 1, "output": 1}) for i in range(400)}
    assert len(update(table, answer(openai=many)).table.models()) == 14 + 300


@pytest.mark.parametrize(
    ("error", "message"),
    [(NetError("O servidor respondeu HTTP 500."), "HTTP 500"), (TimeoutError(), "demorou")],
)
def test_falha_de_rede(table, error, message):
    async def fetch(*args, **kwargs):
        raise error

    with pytest.raises(TokenError, match=message):
        asyncio.run(fetch_updates(table, fetch=fetch))


def test_tempo_limite(table, monkeypatch):
    monkeypatch.setattr(prices, "_UPDATE_SECONDS", 0.01)

    async def fetch(*args, **kwargs):
        await asyncio.sleep(5)

    with pytest.raises(TokenError, match="demorou"):
        asyncio.run(fetch_updates(table, fetch=fetch))
