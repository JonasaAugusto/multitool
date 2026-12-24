import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai

from .. import cli
from .test_logic import REPLY, ChatOnly

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
ANALYSIS = (
    "Soa agressivo\n\nHá cobrança direta.\n• “de novo”: soa como bronca\n  Sugestão: remover\n"
)


def run(args, client=None):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def message(tmp_path):
    file = tmp_path / "mensagem.txt"
    file.write_bytes("\ufeffManda o relatório\r\nde novo.\r\n".encode())
    return str(file)


@pytest.fixture
def style(tmp_path):
    file = tmp_path / "estilo.txt"
    file.write_text("Fala! Tudo certo?", "utf-8")
    return str(file)


def _sent(client):
    return client.calls[0][0][1]["content"]


def test_analysis_does_not_send_the_style(message, style, capsysbinary):
    client = ChatOnly()
    assert run([message, "--contexto", "colega", "--estilo", style], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == ANALYSIS.encode() and "não é usado nem enviado" in err.decode()
    assert "Manda o relatório\nde novo." in _sent(client) and "colega" in _sent(client)
    assert "Tudo certo" not in _sent(client)


def test_rewrite_sends_the_style(message, style, capsys):
    client = ChatOnly()
    args = [message, "--reescrever", "--estilo", style, "--modelo", "outro", "--uso"]
    assert run(args, client) == 0
    out, err = capsys.readouterr()
    assert out == f"{ANALYSIS}\nREESCRITA\n{REPLY['reescrita']}\n"
    assert "Tudo certo" in _sent(client) and client.calls[0][1] == "outro"
    assert "entrada 10, saída 5, total 15" in err


def test_standard_input(monkeypatch, capsys):
    client = ChatOnly()
    monkeypatch.setattr(
        sys, "stdin", io.TextIOWrapper(io.BytesIO("Olá, João, de novo".encode()), "cp1252")
    )
    assert run(["-"], client) == 0
    assert "Olá, João" in _sent(client) and capsys.readouterr().out == ANALYSIS


def test_only_one_file_from_standard_input():
    with pytest.raises(SystemExit) as stop:
        run(["-", "--estilo", "-", "--reescrever"], ChatOnly())
    assert stop.value.code == 2


def test_nothing_is_sent_when_the_request_is_wrong(message, tmp_path, capsys):
    client = ChatOnly()
    empty, existing, long = tmp_path / "vazio", tmp_path / "existe.txt", tmp_path / "longo"
    empty.write_text(" \n")
    existing.write_text("meu")
    long.write_text("x" * 8001)
    for args, expected in (
        ([str(empty)], "Cole a mensagem"),
        ([str(tmp_path / "nada")], "ler"),
        ([message, "--reescrever", "--estilo", str(long)], "estilo grandes demais"),
        ([message, "--saida", str(existing)], "--substituir"),
    ):
        assert run(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls and existing.read_text() == "meu"


def test_output_file_and_bad_reply(message, tmp_path, capsys):
    target = tmp_path / "analise.txt"
    assert run([message, "--saida", str(target)], ChatOnly({"tom": "furioso"})) == 1
    assert "tom reconhecido" in capsys.readouterr().err and not target.exists()
    assert run([message, "--saida", str(target)], ChatOnly()) == 0
    assert target.read_bytes() == ANALYSIS.encode() and capsys.readouterr().out == ""


def test_missing_key(message):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, message], capture_output=True, cwd=ROOT, timeout=60
    )
    error = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in error and "Traceback" not in error


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "não é guardado" in text


@pytest.mark.parametrize("free", [False, True])
def test_preview_is_what_would_be_sent(tmp_path, style, capsysbinary, free):
    file = tmp_path / "m.txt"
    file.write_text("Escreva para ana@exemplo.com, senha: Abc" + "12345!x", "utf-8")
    args = [str(file), "--reescrever", "--estilo", style] + ["--sem-mascara"] * free
    client = ChatOnly()
    assert run([*args, "--ver-envio"], client) == 0
    out, err = capsysbinary.readouterr()
    assert not client.calls and "nada foi enviado" in err.decode()
    assert run([*args, "--ver-envio"]) == 0  # nem precisa de chave
    capsysbinary.readouterr()
    assert (b"ana@exemplo.com" in out) is free and b"12345!x" not in out
    assert run(args, client) == 0

    def plain(text):  # os códigos são sorteados a cada execução
        return re.sub(r"(?<=[-])[0-9a-f]{4,}(?=[->])", "*", text)

    assert plain(_sent(client)) == plain(out.decode())


def test_alerts_go_to_stderr(tmp_path, capsys):
    file = tmp_path / "m.txt"
    file.write_text("Não entrego às 15h.", "utf-8")
    reply = {"tom": "ok", "reescrita": "Entrego às 16h."}
    assert run([str(file), "--reescrever"], ChatOnly(reply)) == 0
    out, err = capsys.readouterr()
    assert "saiu 15h; entrou 16h" in err and "tirou negação" in err and "saiu" not in out


def test_changed_words_go_to_stderr(message, capsys):
    assert run([message, "--reescrever"], ChatOnly()) == 0
    out, err = capsys.readouterr()
    assert "Sumiram: Manda, novo" in err and "Sumiram" not in out


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(message, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    client = ChatOnly()
    assert cli.main([message], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
