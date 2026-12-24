import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import AIConnectionError, Usage

from .. import cli, logic
from ..generator import build_records
from ..schema import parse_schema
from .test_logic import EMAIL, REPLY, ChatOnly, answer

RECORDS = [{"nome": "Ana Exemplo"}, {"nome": "Bia Teste"}]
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
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


@pytest.mark.parametrize("fmt", logic.FORMATS)
def test_same_bytes_as_the_export_of_the_screen(client, capsysbinary, monkeypatch, fmt):
    monkeypatch.setattr(logic, "new_seed", lambda: 7)
    schema = parse_schema(json.loads(REPLY))
    assert run(["2 leads", "--formato", fmt], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.export(build_records(schema, 7), fmt)
    assert err.decode("utf-8").splitlines() == ["Dois leads.", "Semente: 7"]
    messages, model, json_mode, _ = client.calls[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "2 leads" in messages[1]["content"] and model is None and json_mode


def test_continues_from_previous_records(tmp_path, capsys):
    previous, target = tmp_path / "dados.json", tmp_path / "ajustado.json"
    previous.write_bytes(logic.export(RECORDS, "json"))
    fields = [{"nome": "nome", "tipo": "nome", "manter": True}, {"nome": "uf", "tipo": "uf"}]
    client = ChatOnly(answer(fields))
    args = ["adicione a uf", "--anterior", str(previous), "--saida", str(target)]
    assert run(args, client) == 0
    records = json.loads(target.read_bytes())
    assert [r["nome"] for r in records] == ["Ana Exemplo", "Bia Teste"]
    assert all(r["uf"] for r in records)
    sent = str(client.calls[0][0])
    assert "Ana" not in sent and "Bia" not in sent and "adicione a uf" in sent
    assert json.loads(previous.read_bytes()) == RECORDS
    assert "Aviso" not in capsys.readouterr().err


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
    assert run(args, client) == 1
    out, err = capsys.readouterr()
    assert out == "" and "mesmo arquivo de --anterior" in err and "outro nome" in err
    assert previous.read_bytes() == before and sorted(tmp_path.iterdir()) == files
    assert not client.calls


def test_quantity_seed_and_repetition_without_ai(tmp_path, capsys):
    first, second, plan = (tmp_path / n for n in ("a.csv", "b.csv", "esquema.json"))
    client = ChatOnly(answer(quantidade=10))
    args = ["clientes", "--quantidade", "1000", "--semente", "7", "--formato", "csv"]
    assert run([*args, "--saida", str(first), "--salvar-esquema", str(plan)], client) == 0
    assert len(first.read_text("utf-8-sig").splitlines()) == 1001
    err = capsys.readouterr().err
    assert "Semente: 7" in err and "Aviso" not in err
    assert json.loads(plan.read_bytes())["semente"] == 7

    args = ["--esquema", str(plan), "--formato", "csv", "--saida", str(second)]
    assert run(args) == 0  # sem cliente e sem chave
    assert second.read_bytes() == first.read_bytes()
    assert run([*args, "--semente", "8", "--substituir"]) == 0
    assert second.read_bytes() != first.read_bytes()


def test_saved_schema_of_an_adjustment_needs_the_previous_set(tmp_path, capsys):
    previous, target, plan = (tmp_path / n for n in ("antes.json", "a.json", "esquema.json"))
    previous.write_bytes(logic.export(RECORDS, "json"))
    fields = [{"nome": "nome", "tipo": "nome", "manter": True}, {"nome": "uf", "tipo": "uf"}]
    old = ["--anterior", str(previous)]
    args = ["mais uf", *old, "--saida", str(target), "--salvar-esquema", str(plan)]
    assert run(args, ChatOnly(answer(fields))) == 0
    assert "mesmo --anterior" in capsys.readouterr().err
    assert cli.main(["--esquema", str(plan), *old, "--saida", str(tmp_path / "b.json")]) == 0
    assert (tmp_path / "b.json").read_bytes() == target.read_bytes()
    assert cli.main(["--esquema", str(plan)]) == 0
    assert "Sem conjunto anterior" in capsys.readouterr().err


def test_schema_destination_is_checked_before_sending(client, tmp_path, capsys):
    plan = tmp_path / "esquema.json"
    plan.write_text("meu")
    save = ["--salvar-esquema", str(plan)]
    for args, expected in (
        (["x", *save], "--substituir"),
        (["x", *save, "--saida", str(plan), "--substituir"], "mesmo arquivo"),
        (["x", *save, "--anterior", str(plan), "--substituir"], "mesmo arquivo de --anterior"),
        (["--esquema", str(plan), "--saida", str(plan), "--substituir"], "de --esquema"),
        (["x", "--quantidade", "10001"], "10.000"),
        (["x", "--quantidade", "0"], "a partir de 1"),
        (["--esquema", str(plan)], "JSON válido"),
    ):
        assert run(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and expected in err
    assert plan.read_text() == "meu" and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("3 cães".encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    assert client.calls[0][1] == "outro" and "3 cães" in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in capsysbinary.readouterr().err.decode("utf-8")


@pytest.mark.parametrize(
    "args",
    [
        ["x", "--formato", "xml"],
        ["-", "--anterior", "-"],
        [],
        ["x", "--esquema", "e.json"],
        ["--esquema", "e.json", "--ver-envio"],
        ["x", "--quantidade", "mil"],
    ],
)
def test_usage_errors(client, args):
    with pytest.raises(SystemExit) as stop:
        run(args, client)
    assert stop.value.code == 2 and not client.calls


def test_existing_file_is_refused_before_sending(client, tmp_path, capsys):
    target = tmp_path / "dados.json"
    target.write_text("meu")
    assert run(["2 leads", "--saida", str(target)], client) == 1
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
        assert run(args, client) == 1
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
        (ChatOnly('{"campos": [', finish_reason="length"), "menos campos"),
        (ChatOnly(answer([], mensagem="Só gero dados.")), "Só gero dados."),
    ):
        assert run(["x", "--saida", str(target)], client) == 1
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
    assert "só os nomes e tipos dos campos" in text and "enviados à DeepSeek" in text
    assert "DEEPSEEK_API_KEY" in text


def test_preview_shows_only_names_and_types_and_sends_nothing(client, tmp_path, capsysbinary):
    previous, target = tmp_path / "dados.json", tmp_path / "saida.json"
    previous.write_bytes(logic.export(RECORDS, "json"))
    target.write_text("meu")
    args = [f"como {EMAIL}", "--anterior", str(previous), "--saida", str(target), "--ver-envio"]
    for used in (client, None):  # sem cliente também não há chave
        assert run(args, used) == 0
    out, err = (stream.decode("utf-8") for stream in capsysbinary.readouterr())
    assert '"nome":"nome","tipo":"nome"' in out and "[[EMAIL-" in out
    assert not any(text in out + err for text in ("Ana Exemplo", "Bia Teste", EMAIL))
    assert "nada foi enviado" in err and "EMAIL 1" in err
    assert not client.calls and target.read_text() == "meu"
    assert run([*args, "--sem-mascara"], client) == 0
    assert EMAIL in capsysbinary.readouterr().out.decode("utf-8") and not client.calls


def test_preview_is_what_goes(client, capsysbinary, monkeypatch):
    monkeypatch.setattr("featherbox_kit.prompts.secrets.token_hex", lambda size: "a1" * size)
    assert run(["2 leads", "--ver-envio"], client) == 0
    shown = capsysbinary.readouterr().out.decode("utf-8")
    assert run(["2 leads"], client) == 0
    assert client.calls[0][0][1]["content"] == shown


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(client, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    assert cli.main(["2 leads"], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
