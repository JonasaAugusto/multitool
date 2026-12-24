import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_ics import read
from .test_logic import REPLY, ChatOnly, Reader, long_text

TEXT = "Revise a documentação.\nAtualize o logo."
TASKS = logic.parse_extraction(json.loads(REPLY), TEXT).tasks
OUTPUT = logic.export(TASKS, "md")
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
    file = tmp_path / "email.txt"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


@pytest.mark.parametrize("fmt", list(logic.FORMATS))
def test_same_bytes_as_the_export_of_the_screen(source, client, capsysbinary, fmt):
    assert run([source, "--formato", fmt], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.export(TASKS, fmt)
    assert err.decode("utf-8").split("\n")[1].strip() == "• Qual logo?"
    if fmt == "csv":
        assert b"\r\n'=Atualizar logo;" in out


def test_reference_date(source, client):
    assert run([source, "--hoje", "2026-01-05"], client) == 0
    assert "Hoje é 2026-01-05 (segunda-feira)." in client.calls[0][0][1]["content"]


def test_preview_shows_what_would_be_sent_without_sending(tmp_path, client, capsysbinary):
    file = tmp_path / "email.txt"
    file.write_text("Mande a nota para ana" + "@exemplo.com", "utf-8")
    assert run([str(file), "--ver-envio", "--hoje", "2026-01-05"]) == 0  # sem chave
    out, err = capsysbinary.readouterr()
    assert b"[[EMAIL-" in out and b"exemplo.com" not in out and b"2026-01-05" in out
    assert "EMAIL 1" in err.decode("utf-8")
    assert run([str(file), "--sem-mascara"], client) == 0
    assert "ana" + "@exemplo.com" in client.calls[0][0][1]["content"]


def test_no_tasks(source, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
    assert run([source, "--saida", str(target)], ChatOnly('{"tarefas": []}')) == 1
    assert "nenhuma tarefa" in capsys.readouterr().err and not target.exists()


@pytest.mark.parametrize("option", [("--formato", "xml"), ("--hoje", "05/01/2026")])
def test_unknown_option_is_a_usage_error(source, client, option):
    with pytest.raises(SystemExit) as stop:
        run([source, *option], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.txt", tmp_path / "latin.txt"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "tarefas.md"
    assert run([source, "--saida", str(target)], ChatOnly("{}")) == 1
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


def test_calendar(source, tmp_path, capsys):
    items = [("A", "2090-01-06"), ("B", "sexta"), ("C", "07/01/2090"), ("D", None), ("E", "")]
    reply = {"tarefas": [{"titulo": title, "prazo": due} for title, due in items]}
    target = tmp_path / "tarefas.ics"
    arguments = [source, "--formato", "ics", "--hoje", "2090-01-05", "--saida", str(target)]
    assert run(arguments, ChatOnly(json.dumps(reply))) == 0
    assert [event["SUMMARY"] for event in read(target.read_bytes())] == ["A", "C"]
    err = capsys.readouterr().err
    assert "de fora 3: B; D; E" in err and "05/01/2090 (quinta-feira)" in err
    assert "• B: prazo a confirmar" in err and "calculado a partir de 05/01/2090" in err


def test_calendar_without_any_date_creates_nothing(source, tmp_path, capsys):
    target = tmp_path / "tarefas.ics"
    reply = ChatOnly('{"tarefas": [{"titulo": "A"}]}')
    assert run([source, "--formato", "ics", "--saida", str(target)], reply) == 1
    assert "prazo com data" in capsys.readouterr().err and not target.exists()


def test_json_and_csv_gain_the_source_and_the_problems(source, client, capsysbinary):
    assert run([source, "--formato", "json"], client) == 0
    first = json.loads(capsysbinary.readouterr().out)["tarefas"][0]
    assert list(first) == [
        *("titulo", "prioridade", "prazo", "responsavel", "detalhes", "trecho", "problemas")
    ]
    assert first["trecho"] == "Revise a documentação" and isinstance(first["problemas"], list)
    assert run([source, "--formato", "csv"], client) == 0
    header = capsysbinary.readouterr().out.decode("utf-8-sig").splitlines()[0]
    assert header == "tarefa;prioridade;prazo;responsavel;detalhes;trecho;problemas"


def test_incomplete_list_is_written_but_reported_as_a_failure(tmp_path, capsys):
    file, target = tmp_path / "longo.txt", tmp_path / "tarefas.md"
    file.write_text(long_text(400, "\n"), "utf-8")
    assert run([str(file), "--saida", str(target)], Reader(broken=[2])) == 1
    err = capsys.readouterr().err
    assert "a parte 2 de" in err and "Erro: lista incompleta" in err
    assert "Tarefa 0" in target.read_text("utf-8")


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
