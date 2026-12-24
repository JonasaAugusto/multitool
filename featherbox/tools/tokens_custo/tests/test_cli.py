import asyncio
import io
import json
import socket
import sys
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from featherbox_kit.download import ModelError

from .. import cli, logic, prices, report, vocab

OPUS = "anthropic/claude-opus-5-6"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    connect = socket.socket.connect

    def local_only(self, address):
        # no Windows, o laço do asyncio liga dois sockets dele mesmo
        assert address[0] == "127.0.0.1", "tentou usar a rede"
        return connect(self, address)

    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", local_only)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def run(capfdbinary, tmp_path, monkeypatch):
    """Executa e devolve (código, saída, erros). Nunca olha a pasta de modelos do computador."""
    monkeypatch.setattr(logic, "default_models_dir", lambda: tmp_path / "sem-modelos")

    def call(*args):
        code = cli.main([str(arg) for arg in args])
        out, err = capfdbinary.readouterr()
        return code, out.decode("utf-8"), err.decode("utf-8")

    return call


@pytest.fixture
def text(tmp_path):
    file = tmp_path / "texto.txt"
    file.write_text("Olá, mundo\n", encoding="utf-8")  # 12 bytes: 3 tokens na estimativa
    return file


@pytest.fixture
def models_dev(monkeypatch):
    """Troca o download por uma resposta pronta e conta os pedidos."""
    calls = []
    fetch_updates = prices.fetch_updates
    cost = {"input": 3, "output": 12}
    item = {"name": "N", "modalities": {"input": ["text"], "output": ["text"]}, "cost": cost}

    async def fetch(url, **options):
        calls.append(url)
        data = {"openai": {"models": {"gpt-4o": item, "gpt-novo": item}}}
        return SimpleNamespace(data=json.dumps(data).encode())

    monkeypatch.setattr(prices, "fetch_updates", lambda table: fetch_updates(table, fetch=fetch))
    return calls


def test_contar_sem_vocabulario_diz_que_e_estimativa(run, text):
    code, out, err = run("contar", text, "--modelo", OPUS, "--saida-tokens", 1000)
    assert (code, err) == (0, "")
    assert "tokens: cerca de 3 (estimativa)" in out
    assert "custo estimado (padrão): cerca de US$ 0,02" in out  # 3 × 4 + 1000 × 20, por milhão
    assert "preço de 24/12/2026" in out and "página oficial: https://platform.claude.com/" in out
    assert "Estimativa grosseira" in out and "US$" in out.splitlines()[-1]


def test_json(run, text):
    code, out, _ = run("contar", text, "--modelo", "deepseek-flash", "--json", "--cache", 1)
    (line,) = json.loads(out)
    assert code == 0 and (line["tokens"], line["exata"], line["contagem"]) == (
        3,
        False,
        "estimativa",
    )
    assert "não foi baixado" in line["explicacao"] and line["moeda"] == "USD"
    off_peak, peak = line["custos"]
    assert (off_peak["faixa"], peak["faixa"]) == ("fora_do_pico", "pico")
    assert Decimal(off_peak["total_estimado"]) == Decimal("0.000000303")
    assert Decimal(peak["parcelas"]["cache lido"]) == Decimal("0.000000006")
    assert off_peak["fonte"].startswith("https://api-docs.deepseek.com/")
    assert (off_peak["data"], off_peak["oficial"]) == ("2026-12-24", True)


def test_entrada_padrao_e_todos_os_modelos(run, monkeypatch):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO("é".encode())))
    code, out, _ = run("contar", "-", "--json")
    lines = json.loads(out)
    assert code == 0 and [line["modelo"] for line in lines] == prices.PriceTable.load().models()
    assert {line["tokens"] for line in lines} == {1}


def test_modelo_sem_preco(run, text):
    code, out, err = run("contar", text, "--modelo", "outro/x")
    assert code == 0 and "cerca de 3" in out and "custo: preço desconhecido" in out
    assert report.NO_PRICE in err and "US$ 0" not in out
    (line,) = json.loads(run("contar", text, "--modelo", "outro/x", "--json")[1])
    assert line["custos"] == [] and line["aviso"] == report.NO_PRICE


def test_cache_maior_que_o_texto_nao_vira_custo(run, text):
    code, out, err = run("contar", text, "--modelo", OPUS, "--cache", 999)
    assert code == 0 and "custo: não calculado" in out and "não podem passar" in err


def test_modelos(run):
    code, out, _ = run("modelos")
    assert code == 0 and "entrada US$ 4; cache lido US$ 0,2;" in out
    assert "cache gravado desconhecido" in out and "acima de 272.000 tokens de entrada" in out
    data = json.loads(run("modelos", "--json")[1])
    assert len(data) == 14 and data[0]["contagem_exata"] and data[0]["precos"][0]["oficial"]


def test_saida_nao_troca_arquivo_sem_pedir(run, text, tmp_path):
    target = tmp_path / "conta.json"
    assert run("contar", text, "--json", "--saida", target)[:2] == (0, "")
    assert len(json.loads(target.read_text(encoding="utf-8"))) == 14
    code, _, err = run("contar", text, "--saida", target)
    assert code == 1 and "--substituir" in err
    code, _, err = run("contar", text, "--saida", text, "--substituir")
    assert code == 1 and "próprio texto" in err
    assert text.read_text(encoding="utf-8") == "Olá, mundo\n"


def test_erros(run, text, tmp_path):
    (tmp_path / "ruim.json").write_text("{", encoding="utf-8")
    (tmp_path / "latin.txt").write_bytes(b"\xe9 ")
    for args, message in (
        (("contar", tmp_path / "falta.txt"), "não foi possível ler"),
        (("contar", tmp_path / "latin.txt"), "UTF-8"),
        (("contar", text, "--precos", tmp_path / "falta.json"), "não existe"),
        (("contar", text, "--precos", tmp_path / "ruim.json"), "JSON válido"),
    ):
        code, out, err = run(*args)
        assert (code, out) == (1, "") and message in err


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["contar"],
        ["contar", "x", "--cache", "-1"],
        ["contar", "x", "--saida-tokens", "1.5"],
        ["baixar-vocabulario", "outro"],
        ["atualizar-precos", "--confirmar"],
    ],
)
def test_uso_errado(args, capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(args)
    assert caught.value.code == 2


def test_ajuda_diz_o_que_acessa_a_internet(capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert caught.value.code == 0 and "nunca sai deste computador" in out
    assert "models.dev, que não é a página oficial" in out


def test_baixar_mostra_origem_e_tamanho(run, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(vocab, "download", lambda *args: calls.append(args[:2]))
    code, out, err = run("baixar-vocabulario", "deepseek", "--modelos-dir", tmp_path / "m")
    assert (code, out) == (0, "") and calls == [(tmp_path / "m", "deepseek")]
    assert "6 MB" in err and "https://huggingface.co/deepseek-ai/" in err and "MIT" in err

    def broken(*args):
        raise ModelError("Falha na conexão.")

    monkeypatch.setattr(vocab, "download", broken)
    code, _, err = run("baixar-vocabulario", "o200k")
    assert code == 1 and "Erro: Falha na conexão." in err


def test_atualizar_sem_confirmar_nao_grava(run, models_dev, tmp_path):
    file = tmp_path / "precos.json"
    code, out, err = run("atualizar-precos", "--precos", file)
    assert code == 0 and not file.exists() and models_dev == [prices.UPDATE_URL]
    assert "openai/gpt-4o: entrada 2,5" in out and "openai/gpt-novo: sem preço →" in out
    assert "não é a página oficial" in err and "Nada foi gravado" in err


def test_atualizar_confirmado_vale_nos_outros_comandos(run, models_dev, text, tmp_path):
    file = tmp_path / "precos.json"
    assert run("atualizar-precos", "--precos", file, "--confirmar")[0] == 0
    code, out, _ = run("contar", text, "--precos", file, "--modelo", "gpt-novo")
    assert code == 0 and "models.dev, não oficial: models.dev" in out
    assert f"preço de {date.today():%d/%m/%Y}" in out
    (line,) = json.loads(run("contar", text, "--precos", file, "--modelo", "gpt-4o", "--json")[1])
    assert line["custos"][0]["oficial"] is False
    assert run("atualizar-precos", "--precos", file, "--confirmar")[1].startswith("Nenhum preço")


@pytest.mark.parametrize("content", ["[]", "{}", '{"versao": 9}'])
def test_arquivo_de_precos_nao_entendido_nao_e_trocado(run, models_dev, text, tmp_path, content):
    file = tmp_path / "precos.json"
    file.write_text(content, encoding="utf-8")
    code, _, err = run("contar", text, "--precos", file)
    assert code == 0 and "Aviso: Os preços salvos" in err
    code, _, err = run("atualizar-precos", "--precos", file, "--confirmar")
    assert code == 1 and "antes de gravar" in err and models_dev == []
    assert file.read_text(encoding="utf-8") == content


def test_deepseek_sem_pico_conhecido(run, text, tmp_path, monkeypatch):
    item = {"input": 1, "output": 2}
    item = {"name": "V9", "modalities": {"input": ["text"], "output": ["text"]}, "cost": item}

    async def fetch(*args, **kwargs):
        data = {"deepseek": {"models": {"deepseek-v9": item}}}
        return SimpleNamespace(data=json.dumps(data).encode())

    table = asyncio.run(prices.fetch_updates(prices.PriceTable.load(), fetch=fetch)).table
    file = tmp_path / "precos.json"
    file.write_text(json.dumps(table.to_dict()), encoding="utf-8")
    out = run("contar", text, "--precos", file, "--modelo", "deepseek-v9")[1]
    assert "custo estimado (pico): preço desconhecido" in out


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", "US$ 0"),
        ("0.000000303", "US$ 0,000000303"),
        ("0.0200012", "US$ 0,02"),
        ("0.9999", "US$ 1"),
        ("1234.5", "US$ 1.234,50"),
    ],
)
def test_valor_pequeno_nao_vira_zero(value, expected):
    assert report.money(Decimal(value)) == expected
