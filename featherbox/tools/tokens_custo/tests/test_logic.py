import hashlib
import os
import subprocess
import sys
import threading
from dataclasses import replace

import pytest

from featherbox_kit.download import ModelFile, Progress

from .. import logic, vocab


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    """Vocabulários mínimos: cada caractere é um token, menos a marca especial, inteira."""
    from tokenizers import Regex, Tokenizer, models, pre_tokenizers

    chars = "abcdefghijklmnopqrstuvwxyz <|>é"
    tokenizer = Tokenizer(models.WordLevel({c: i for i, c in enumerate(chars)} | {"?": 99}, "?"))
    tokenizer.pre_tokenizer = pre_tokenizers.Split(Regex("."), "isolated")
    tokenizer.add_special_tokens(["<|endoftext|>"])
    data = tokenizer.to_str().encode()
    for name in vocab.VOCABULARIES:
        install(monkeypatch, tmp_path, name, data)
    monkeypatch.setattr(logic, "_loaded", {})
    return tmp_path


def install(monkeypatch, folder, name, data):
    file = ModelFile("tokenizer.json", len(data), hashlib.sha256(data).hexdigest())
    monkeypatch.setitem(vocab.VOCABULARIES, name, replace(vocab.VOCABULARIES[name], file=file))
    (folder / name).mkdir(exist_ok=True)
    (folder / name / "tokenizer.json").write_bytes(data)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("deepseek/deepseek-flash", ("deepseek", True)),
        ("deepseek-v4-pro", ("deepseek", True)),
        ("openai/gpt-4o", ("o200k", True)),
        ("gpt-4.1-mini", ("o200k", True)),
        ("openai/gpt-5.5-pro", ("o200k", True)),
        ("openai/gpt-6.2-sol", ("o200k", False)),
        ("anthropic/claude-opus-5-6", ("o200k", False)),
        ("google/gemini-helium", ("o200k", False)),
        ("gemini-4-neon", ("o200k", False)),
        ("deepseek-flash-x", None),
        ("gpt-4o-2024-08-06", None),
        ("gpt-4", None),
        ("google/gpt-4o", None),
        ("outro/gpt-4o", None),
        ("", None),
    ],
)
def test_vocabulario_de_cada_modelo(model, expected):
    assert logic.vocabulary_for(model) == expected


@pytest.mark.parametrize("model", ["deepseek/deepseek-flash", "gpt-4o"])
def test_exata_so_com_o_vocabulario(models_dir, model):
    result = logic.count("abc é", model, models_dir)
    assert (result.tokens, result.exact) == (5, True)
    assert "exata" in result.explanation and "formatação" in result.explanation


@pytest.mark.parametrize(
    ("model", "reason"),
    [
        ("anthropic/claude-opus-5-6", "não publica o vocabulário"),
        ("google/gemini-helium", "não publica o vocabulário"),
        ("openai/gpt-6-luna", "tiktoken"),
    ],
)
def test_estimativa_diz_o_motivo(models_dir, model, reason):
    result = logic.count("abc", model, models_dir)
    assert (result.tokens, result.exact) == (3, False)
    assert result.explanation.startswith("Estimativa") and reason in result.explanation
    without = logic.count("abc", model, None)
    assert without.exact is False and reason in without.explanation


@pytest.mark.parametrize("folder", [True, False])
def test_sem_vocabulario_e_estimativa_grosseira(tmp_path, folder):
    result = logic.count("ééé", "deepseek-flash", tmp_path if folder else None)
    assert (result.tokens, result.exact) == (2, False)  # 6 bytes
    assert "grosseira" in result.explanation and "não foi baixado" in result.explanation


def test_modelo_desconhecido_e_estimativa(models_dir):
    result = logic.count("abcde", "outro/modelo", models_dir)
    assert (result.tokens, result.exact) == (2, False)
    assert "não é conhecido" in result.explanation


def test_marca_especial_e_texto_comum(models_dir):
    assert logic.count("a<|endoftext|>b", "gpt-4o", models_dir).tokens == 15


def test_texto_vazio(models_dir):
    assert logic.count("", "gpt-4o", models_dir).tokens == 0
    assert logic.count("", "gpt-4o", None).tokens == 0


@pytest.mark.parametrize("damage", ["tamanho", "conteudo", "json"])
def test_vocabulario_corrompido(models_dir, monkeypatch, damage):
    path = models_dir / "o200k" / "tokenizer.json"
    if damage == "tamanho":
        path.write_bytes(path.read_bytes()[:-9])
    elif damage == "conteudo":  # mesmo tamanho e ainda legível: contaria errado
        path.write_bytes(path.read_bytes().replace(b'"a":0', b'"A":0'))
    else:
        install(monkeypatch, models_dir, "o200k", b"{}")
    with pytest.raises(logic.TokenError, match="corrompido.*Baixe-o de novo"):
        logic.count("abc", "gpt-4o", models_dir)


def test_cada_vocabulario_e_carregado_uma_vez(models_dir):
    logic.count("a", "gpt-4o", models_dir)
    first = logic._loaded["o200k"]
    logic.count("a", "deepseek-flash", models_dir)
    logic.count("b", "claude-opus-5-6", models_dir)
    assert logic._loaded["o200k"] is first and list(logic._loaded) == ["o200k", "deepseek"]
    os.utime(models_dir / "o200k" / "tokenizer.json", (1, 1))  # trocado em disco: lê de novo
    logic.count("a", "gpt-4o", models_dir)
    assert logic._loaded["o200k"] is not first


def test_varios_modelos_leem_o_texto_uma_vez_por_vocabulario(models_dir, monkeypatch):
    calls = []
    tokens = logic._tokens
    monkeypatch.setattr(logic, "_tokens", lambda *args: calls.append(args[2]) or tokens(*args))
    models = [
        "deepseek-flash",
        "gpt-4o",
        "claude-opus-5-6",
        "gemini-helium",
        "deepseek-v4-pro",
        "x",
    ]
    found = logic.count_many("abc", models, models_dir)
    assert calls == ["deepseek", "o200k"] and list(found) == models
    assert found == {model: logic.count("abc", model, models_dir) for model in models}


def test_limites_do_texto(monkeypatch):
    monkeypatch.setattr(logic, "MAX_CHARS", 3)
    with pytest.raises(logic.TokenError, match="limite de 3"):
        logic.count("abcd", "gpt-4o", None)
    with pytest.raises(logic.TokenError) as caught:
        logic.count("a\ud800", "gpt-4o", None)
    assert caught.value.__cause__ is None and "ud800" not in str(caught.value)


def test_vocabularios_com_origem_fixa():
    for name, item in vocab.VOCABULARIES.items():
        assert item.id == name and item.license == "MIT"
        revision = item.source.rpartition("/")[2]
        assert len(revision) == 40 and f"/resolve/{revision}/" in item.url


def test_download_usa_uma_pasta_por_vocabulario_e_troca_o_estragado(models_dir, monkeypatch):
    calls = []
    monkeypatch.setattr(vocab, "fetch", lambda *args: calls.append(args))
    path = models_dir / "o200k" / "tokenizer.json"
    progress, cancel = Progress(), threading.Event()
    assert vocab.download(models_dir, "o200k", progress, cancel) == path
    assert path.is_file()
    path.write_bytes(b"x" * path.stat().st_size)
    vocab.download(models_dir, "o200k", progress, cancel)
    assert not path.exists()
    item = vocab.VOCABULARIES["o200k"]
    assert calls[1] == (path.parent, [(item.url, item.file)], progress, cancel)


def test_pasta_padrao(models_dir, tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "dados")}
    own = tmp_path / "dados" / "tokens_custo" / "modelos"
    app = tmp_path / "dados" / "Featherbox" / "models" / "tokens_custo"
    assert logic.default_models_dir(env) == own and not own.exists()
    app.mkdir(parents=True)
    assert logic.default_models_dir(env) == app
    (own / "o200k").mkdir(parents=True)
    source = models_dir / "o200k" / "tokenizer.json"
    (own / "o200k" / "tokenizer.json").write_bytes(source.read_bytes())
    assert logic.default_models_dir(env) == own


def test_importar_nao_carrega_bibliotecas_pesadas():
    package = __package__.rpartition(".")[0]
    code = (
        f"import sys, {package}.logic; "
        "assert not {'tokenizers', 'httpx'} & set(sys.modules), 'pesado'"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
