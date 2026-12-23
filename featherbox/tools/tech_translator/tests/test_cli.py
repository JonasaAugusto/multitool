import io
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import REPLY, ChatOnly

TEXT = "Roll back the deploy.\nThen open a pull request."
OUTPUT = f"{REPLY}\n".encode()
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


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
    args = [source, "--direcao", "en-pt", "--contexto", "fila = queue"]
    assert cli.main(args, client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and err == b""
    messages, _, json_mode, _ = client.calls[0]
    sent = messages[1]["content"]
    assert TEXT in sent and "inglês para o português" in sent and "fila = queue" in sent
    assert json_mode is False


def test_truncated_reply_warns(source, capsys):
    assert cli.main([source], ChatOnly("metade", finish_reason="length")) == 0
    out, err = capsys.readouterr()
    assert out == "metade\n" and "incompleta" in err


def test_long_context_is_refused_instead_of_cut(source, client, capsys):
    context = "x" * (logic.MAX_CONTEXT_CHARS + 1)
    assert cli.main([source, "--contexto", context], client) == 1
    assert "Contexto longo demais" in capsys.readouterr().err and not client.calls


def test_unknown_option_is_a_usage_error(source, client):
    with pytest.raises(SystemExit) as stop:
        cli.main([source, "--direcao", "fr"], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert cli.main(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "traducao.md"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.md", tmp_path / "latin.md"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert cli.main([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "traducao.md"
    assert cli.main([source, "--saida", str(target)], ChatOnly("  ")) == 1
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
