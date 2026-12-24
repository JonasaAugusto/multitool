import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import REPLY, ChatOnly

TEXT = "Revise a documentação.\nAtualize o logo."
TASKS = logic.parse_extraction(json.loads(REPLY), TEXT).tasks
OUTPUT = logic.export(TASKS, "md")
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "email.txt"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


@pytest.mark.parametrize("fmt", list(logic.FORMATS))
def test_same_bytes_as_the_export_of_the_screen(source, client, capsysbinary, fmt):
    assert cli.main([source, "--formato", fmt], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.export(TASKS, fmt)
    assert err.decode("utf-8").split("\n")[1].strip() == "• Qual logo?"
    if fmt == "csv":
        assert b"\r\n'=Atualizar logo;" in out


def test_reference_date(source, client):
    assert cli.main([source, "--hoje", "2026-01-05"], client) == 0
    assert "Hoje é 2026-01-05 (segunda-feira)." in client.calls[0][0][1]["content"]


def test_preview_shows_what_would_be_sent_without_sending(tmp_path, client, capsysbinary):
    file = tmp_path / "email.txt"
    file.write_text("Mande a nota para ana" + "@exemplo.com", "utf-8")
    assert cli.main([str(file), "--ver-envio", "--hoje", "2026-01-05"]) == 0  # sem chave
    out, err = capsysbinary.readouterr()
    assert b"[[EMAIL-" in out and b"exemplo.com" not in out and b"2026-01-05" in out
    assert "EMAIL 1" in err.decode("utf-8")
    assert cli.main([str(file), "--sem-mascara"], client) == 0
    assert "ana" + "@exemplo.com" in client.calls[0][0][1]["content"]


def test_no_tasks(source, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
    assert cli.main([source, "--saida", str(target)], ChatOnly('{"tarefas": []}')) == 1
    assert "nenhuma tarefa" in capsys.readouterr().err and not target.exists()


@pytest.mark.parametrize("option", [("--formato", "xml"), ("--hoje", "05/01/2026")])
def test_unknown_option_is_a_usage_error(source, client, option):
    with pytest.raises(SystemExit) as stop:
        cli.main([source, *option], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert cli.main(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.txt", tmp_path / "latin.txt"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert cli.main([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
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
