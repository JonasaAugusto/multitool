import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import cli
from .test_logic import REPLY, ChatOnly

TEXT = "quero testes\npara um cadastro"
OUTPUT = "Você é revisor. Revise [arquivo].\n".encode()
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
    file = tmp_path / "pedido.txt"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


def test_prints_only_the_prompt(source, client, capsysbinary):
    assert run([source, "--destino", "codigo", "--idioma", "en"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and err == b""
    sent = client.calls[0][0][1]["content"]
    assert TEXT in sent and "agente de programação" in sent and "inglês" in sent


def test_notes_go_to_stderr(source, client, capsysbinary):
    assert run([source, "--notas"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and "• papel" in err.decode("utf-8")


def test_unknown_option_is_a_usage_error(source, client):
    with pytest.raises(SystemExit) as stop:
        run([source, "--destino", "outro"], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "prompt.txt"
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
    for file, expected in ((empty, "Descreva"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "prompt.txt"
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


def test_adjust_sends_one_request_and_prints_the_new_prompt(source, client, capsysbinary):
    assert run([source, "--ajustar", "mais curto", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and "total 15" in err.decode("utf-8") and len(client.calls) == 1
    sent = client.calls[0][0][1]["content"]
    assert TEXT in sent and "\nmais curto\n" in sent


def test_adjust_warns_on_stderr(tmp_path, client, capsys):
    file = tmp_path / "prompt.md"
    file.write_text("Revise [tom] para {{nome}}. " + "Mantenha os exemplos. " * 9, "utf-8")
    assert run([str(file), "--ajustar", "mude o tom"], client) == 0
    out, err = capsys.readouterr()
    assert out.encode() == OUTPUT
    assert "Aviso: O prompt encolheu" in err and "[tom], {{nome}}" in err


def test_adjust_that_changes_nothing(tmp_path, client, capsys):
    file = tmp_path / "prompt.md"
    file.write_bytes(OUTPUT)
    assert run([str(file), "--ajustar", "revise"], client) == 0
    out, err = capsys.readouterr()
    assert out.encode() == OUTPUT and "Nada mudou" in err


@pytest.mark.parametrize("extra", [[], ["--ajustar", "mais curto"]])
def test_preview_is_what_is_sent_and_needs_no_key(tmp_path, client, capsysbinary, extra):
    file = tmp_path / "prompt.md"
    email = "ana" + "@exemplo.com"
    file.write_text(f"Fale com {email}", "utf-8")
    assert run([str(file), *extra, "--ver-envio"]) == 0
    shown, err = (stream.decode("utf-8") for stream in capsysbinary.readouterr())
    assert email not in shown and "nada foi enviado" in err and "EMAIL 1" in err
    assert run([str(file), *extra], client) == 0

    def fixed(text):  # os códigos sorteados mudam a cada execução
        return re.sub(r"-[0-9a-f]{4,16}(?=[->\]])", "-código", text)

    assert fixed(client.calls[0][0][1]["content"]) == fixed(shown)
    capsysbinary.readouterr()
    assert run([str(file), *extra, "--ver-envio", "--sem-mascara"]) == 0
    assert email in capsysbinary.readouterr()[0].decode("utf-8")


def test_compare_uses_no_ai(tmp_path, client, capsys):
    old, new = tmp_path / "anterior.md", tmp_path / "atual.md"
    old.write_text("Use dois exemplos.", "utf-8")
    new.write_text("Use três exemplos.", "utf-8")
    assert run([str(new), "--comparar", str(old)], client) == 0
    assert "retirado “dois”; incluído “três”" in capsys.readouterr().out
    new.write_text("x" * 100_001, "utf-8")
    assert run([str(new), "--comparar", str(old)], client) == 1
    assert "grande demais" in capsys.readouterr().err and not client.calls


@pytest.mark.parametrize(
    "args", [["a", "--ajustar", "b", "--comparar", "c"], ["-", "--comparar", "-"]]
)
def test_conflicting_options_are_a_usage_error(args, client):
    with pytest.raises(SystemExit) as stop:
        run(args, client)
    assert stop.value.code == 2 and not client.calls


def test_cut_reply_writes_nothing_and_shows_the_cost(source, client, tmp_path, capsys):
    client.finish_reason = "length"
    target = tmp_path / "prompt.txt"
    args = [source, "--ajustar", "mais curto", "--saida", str(target), "--uso"]
    assert run(args, client) == 1
    err = capsys.readouterr().err
    assert "cortada" in err and "total 15" in err and not target.exists()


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
