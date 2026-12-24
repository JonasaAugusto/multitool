import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import REPLY, ChatOnly

TEXT = "DELETE\nFROM pedidos"
OUTPUT = (
    logic.render(logic.parse_review(json.loads(REPLY)))
    + "\n\nVERSÃO SUGERIDA\nDELETE FROM pedidos WHERE id = :id\n"
).encode()
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "consulta.sql"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    args = [source, "--tipo", "sql", "--dialeto", "SQLite", "--contexto", "tabela grande"]
    assert cli.main(args, client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and err == b""
    assert out.index(b"[ALTA]") < out.index(b"[BAIXA]")
    messages, _, _, options = client.calls[0]
    sent = messages[1]["content"]
    assert "Tipo: SQL." in sent and "SQLite" in sent and "tabela grande" in sent
    assert options == {"reasoning_effort": "high"}


def test_final_line_break_is_not_part_of_the_regex(tmp_path, client):
    file = tmp_path / "expressao.txt"
    file.write_bytes(b"^a+ $\r\n")
    assert cli.main([str(file)], client) == 0
    assert ">\n^a+ $\n</trecho-" in client.calls[0][0][1]["content"]


def test_without_a_suggestion_the_section_is_omitted(source, capsys):
    assert cli.main([source], ChatOnly('{"resumo": "ok", "problemas": []}')) == 0
    out = capsys.readouterr().out
    assert "não garante" in out and "VERSÃO SUGERIDA" not in out


def test_unknown_option_is_a_usage_error(source, client):
    with pytest.raises(SystemExit) as stop:
        cli.main([source, "--tipo", "perl"], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert cli.main(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "analise.txt"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.sql", tmp_path / "latin.sql"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert cli.main([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "analise.txt"
    assert cli.main([source, "--saida", str(target)], ChatOnly("{}")) == 1
    assert "formato esperado" in capsys.readouterr().err and not target.exists()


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
