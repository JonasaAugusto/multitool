import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import CODE, REPLY, ChatOnly

REPORT = logic.render(logic.parse(REPLY, tuple(CODE.split("\n")))) + "\n"
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "rotina.py"
    file.write_bytes(b"\xef\xbb\xbf" + CODE.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    assert cli.main([source, "--linguagem", "Python"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and err == b""
    sent = client.calls[0][0][1]["content"]
    assert "4|     print(x)" in sent and "Linguagem informada: Python" in sent


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(CODE.encode()), "cp1252"))
    assert cli.main(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and client.calls[0][1] == "outro"
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_lines_without_explanation_are_reported(source, capsys):
    reply = {"linhas": [{"inicio": 1, "explicacao": "Define x."}]}
    assert cli.main([source], ChatOnly(json.dumps(reply))) == 0
    out, err = capsys.readouterr()
    assert "(sem explicação)" in out and "2 linha(s) sem explicação" in err


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "explicacao.txt"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == REPORT.encode() and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.py", tmp_path / "latin.py"
    empty.write_text(" \n")
    latin.write_bytes(b"# a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert cli.main([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "explicacao.txt"
    assert cli.main([source, "--saida", str(target)], ChatOnly('{"a": 1}')) == 1
    assert "formato inesperado" in capsys.readouterr().err and not target.exists()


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
