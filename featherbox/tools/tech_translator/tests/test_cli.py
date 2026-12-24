import io
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import CPF, EMAIL, REPLY, SECRET, ChatOnly, Translator, long_text, swap

TEXT = "Roll back the deploy.\nThen open a pull request."
OUTPUT = f"{REPLY}\n".encode()
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run(args, client=None):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "texto.md"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


def test_prints_only_the_translation(source, client, capsysbinary):
    args = [source, "--direcao", "en-pt", "--contexto", "API de filas"]
    assert run(args, client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and err == b""
    messages, _, json_mode, _ = client.calls[0]
    sent = messages[1]["content"]
    assert TEXT in sent and "inglês para o português" in sent and "API de filas" in sent
    assert json_mode is False


def test_interrupted_reply_is_an_error(source, capsys):
    assert run([source, "--uso"], ChatOnly("metade", finish_reason="length")) == 1
    out, err = capsys.readouterr()
    assert out == "" and "cortada" in err


def test_failed_block_is_written_in_the_original_with_code_1(tmp_path, capsys):
    source, target = tmp_path / "longo.md", tmp_path / "saida.md"
    source.write_text(long_text(), encoding="utf-8", newline="")
    client = Translator(swap, {3: "aborted"})
    args = [str(source), "--direcao", "pt-en", "--saida", str(target)]
    assert run(args, client) == 1
    out, err = capsys.readouterr()
    total = len(client.sent)
    assert out == "" and f"Pedido 2 de {total}" in err and "incompleta" in err
    assert f"Aviso: Bloco 3 de {total}: [não traduzido]" in err
    text = target.read_text("utf-8")
    assert text.count("[não traduzido]") == 1 and text.endswith("\n \n")


def test_glossary_file(tmp_path, capsys):
    source, terms = tmp_path / "a.txt", tmp_path / "termos.txt"
    source.write_text("As filas cheias do serviço.", encoding="utf-8")
    terms.write_text("# meus\nfila = queue\nnuvem = cloud\n", encoding="utf-8")
    client = ChatOnly("The full lines of the service.")
    assert run([str(source), "--glossario", str(terms)], client) == 0
    out, err = capsys.readouterr()
    sent = client.calls[0][0][1]["content"]
    assert "fila = queue" in sent and "nuvem" not in sent
    assert out == "The full lines of the service.\n" and "“fila = queue”" in err
    terms.write_text("fila", encoding="utf-8")
    assert run([str(source), "--glossario", str(terms)], client) == 1
    assert "Linha 1" in capsys.readouterr().err and len(client.calls) == 1


def test_comments_are_sent_only_when_asked(tmp_path, capsys):
    source = tmp_path / "a.md"
    source.write_text("Veja o código:\n\n```py\nx = 1  # conta os itens\n```\n", encoding="utf-8")
    for extra, expected in (([], False), (["--traduzir-comentarios"], True)):
        client = Translator(swap)
        assert run([str(source), *extra], client) == 0
        assert ("conta os itens" in client.sent[0][1]["content"]) is expected
        out = capsys.readouterr().out
        assert "x = 1  # " in out and ("conta os itens" in out) is not expected


def test_preview_needs_no_key_and_equals_what_is_sent(tmp_path, monkeypatch, capsysbinary):
    # Sem sorteio, para as duas execuções montarem os mesmos marcadores.
    monkeypatch.setattr("secrets.token_hex", lambda size: "a1b2c3d4e5f60718"[: size * 2])
    source = tmp_path / "a.txt"
    source.write_text(f"Fale com {EMAIL}, CPF {CPF}, chave {SECRET}.", encoding="utf-8")
    for extra in ([], ["--sem-mascara"]):
        monkeypatch.setattr("featherbox_kit.outgoing._recent", [])
        assert run([str(source), "--ver-envio", *extra]) == 0
        shown = capsysbinary.readouterr().out.decode()
        monkeypatch.setattr("featherbox_kit.outgoing._recent", [])
        client = Translator(swap)
        assert run([str(source), *extra], client) == 0
        assert client.sent[0][1]["content"] == shown
        assert SECRET not in shown and (CPF in shown) is bool(extra)
        assert SECRET in capsysbinary.readouterr().out.decode()


def test_long_context_is_refused_instead_of_cut(source, client, capsys):
    context = "x" * (logic.MAX_CONTEXT_CHARS + 1)
    assert run([source, "--contexto", context], client) == 1
    assert "Contexto longo demais" in capsys.readouterr().err and not client.calls


def test_unknown_option_is_a_usage_error(source, client):
    with pytest.raises(SystemExit) as stop:
        run([source, "--direcao", "fr"], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "traducao.md"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.md", tmp_path / "latin.md"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "traducao.md"
    assert run([source, "--saida", str(target)], ChatOnly("  ")) == 1
    assert "vazia" in capsys.readouterr().err and not target.exists()


def test_missing_key(source):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, source], capture_output=True, cwd=ROOT, timeout=60
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "DEEPSEEK_API_KEY" in text


def test_loose_code_warns_before_sending(tmp_path, capsys):
    source = tmp_path / "a.txt"
    source.write_text("Rode isto no servidor:\n\ntotal = somar(1)\n", encoding="utf-8")
    client = Translator(swap)
    assert run([str(source), "--ver-envio"]) == 0
    assert "“total = somar(1)”" in capsys.readouterr().err
    assert run([str(source), "--proteger-linhas"], client) == 0
    out, err = capsys.readouterr()
    assert "total = somar(1)" in out and err == ""
    assert "somar" not in client.sent[0][1]["content"]


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(source, client, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    assert cli.main([source], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
