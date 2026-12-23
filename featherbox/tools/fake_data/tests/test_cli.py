import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import AIConnectionError, Usage

from .. import cli, logic
from .test_logic import REPLY, ChatOnly

RECORDS = json.loads(REPLY)["registros"]
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


@pytest.mark.parametrize("fmt", logic.FORMATS)
def test_same_bytes_as_the_export_of_the_screen(client, capsysbinary, fmt):
    assert cli.main(["2 leads", "--formato", fmt], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.export(RECORDS, fmt)
    assert err.decode("utf-8").strip() == "Dois leads."
    messages, model, json_mode, _ = client.calls[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "2 leads" in messages[1]["content"] and model is None and json_mode


def test_continues_from_previous_records(client, tmp_path):
    previous = tmp_path / "dados.json"
    assert cli.main(["2 leads", "--saida", str(previous)], client) == 0
    changed = ChatOnly('{"registros": [{"nome": "Ana Exemplo", "cidade": "Recife"}]}')
    target = tmp_path / "ajustado.json"
    args = ["adicione cidade", "--anterior", str(previous), "--saida", str(target)]
    assert cli.main(args, changed) == 0
    messages = changed.calls[0][0]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert json.loads(messages[2]["content"]) == {"registros": RECORDS}
    assert "adicione cidade" in messages[3]["content"]
    assert json.loads(target.read_bytes())[0]["cidade"] == "Recife"
    assert json.loads(previous.read_bytes()) == RECORDS


@pytest.mark.parametrize("link", [False, True])
@pytest.mark.parametrize("extra", [[], ["--substituir"]])
def test_previous_records_are_never_the_destination(client, tmp_path, capsys, link, extra):
    previous = tmp_path / "dados.json"
    previous.write_bytes(logic.export(RECORDS, "json"))
    before = previous.read_bytes()
    target = tmp_path / "sub" / ".." / "dados.json"  # o mesmo arquivo, escrito de outro jeito
    (tmp_path / "sub").mkdir()
    if link:
        target = tmp_path / "outro-nome.json"
        os.link(previous, target)
    files = sorted(tmp_path.iterdir())
    args = ["adicione cidade", "--anterior", str(previous), "--saida", str(target), *extra]
    assert cli.main(args, client) == 1
    out, err = capsys.readouterr()
    assert out == "" and "mesmo arquivo de --anterior" in err and "outro nome" in err
    assert previous.read_bytes() == before and sorted(tmp_path.iterdir()) == files
    assert not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("3 cães".encode()), "cp1252"))
    assert cli.main(["-", "--modelo", "outro", "--uso"], client) == 0
    assert client.calls[0][1] == "outro" and "3 cães" in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in capsysbinary.readouterr().err.decode("utf-8")


@pytest.mark.parametrize("args", [["x", "--formato", "xml"], ["-", "--anterior", "-"], []])
def test_usage_errors(client, args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args, client)
    assert stop.value.code == 2 and not client.calls


def test_existing_file_is_refused_before_sending(client, tmp_path, capsys):
    target = tmp_path / "dados.json"
    target.write_text("meu")
    assert cli.main(["2 leads", "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err


def test_input_errors_send_nothing(client, tmp_path, capsys):
    bad = tmp_path / "ruim.json"
    bad.write_text("nome,cidade")
    for args, expected in (
        (["  "], "Descreva"),
        (["x", "--anterior", str(bad)], "JSON válido"),
        (["x", "--anterior", str(tmp_path / "nada")], "ler"),
    ):
        assert cli.main(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_failures_do_not_write(tmp_path, capsys):
    class Offline:
        async def chat(self, messages, **options):
            raise AIConnectionError("Sem conexão.")

    target = tmp_path / "dados.json"
    for client, expected in (
        (Offline(), "Sem conexão"),
        (ChatOnly("{}"), "formato esperado"),
        (ChatOnly('{"registros": [', finish_reason="length"), "menos registros"),
        (ChatOnly('{"mensagem": "Só gero dados.", "registros": []}'), "Só gero dados."),
    ):
        assert cli.main(["x", "--saida", str(target)], client) == 1
        assert expected in capsys.readouterr().err and not target.exists()


def test_missing_key():
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, "2 leads"], capture_output=True, cwd=ROOT, timeout=60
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
