import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import ChatResult, Usage

from .. import cli, logic
from .test_logic import CODE, REPLY, SECRET, Blocks, ChatOnly, long_code

REPORT = logic.render(logic.parse(REPLY, tuple(CODE.split("\n")))) + "\n"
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
    file = tmp_path / "rotina.py"
    file.write_bytes(b"\xef\xbb\xbf" + CODE.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    assert run([source, "--linguagem", "Python"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and err == b""
    sent = client.calls[0][0][1]["content"]
    assert "4|     print(x)" in sent and "Linguagem informada: Python" in sent


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(CODE.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and client.calls[0][1] == "outro"
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_lines_without_explanation_are_reported(source, capsys):
    reply = {"linhas": [{"inicio": 1, "explicacao": "Define x."}]}
    assert run([source], ChatOnly(json.dumps(reply))) == 0
    out, err = capsys.readouterr()
    assert "(sem explicação)" in out and "2 linhas sem explicação: 3 a 4." in err


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "explicacao.txt"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == REPORT.encode() and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.py", tmp_path / "latin.py"
    empty.write_text(" \n")
    latin.write_bytes(b"# a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "explicacao.txt"
    assert run([source, "--saida", str(target)], ChatOnly('{"a": 1}')) == 1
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


@pytest.mark.parametrize("extra", [[], ["--pergunta", "O que faz?"]])
def test_preview_equals_what_is_sent_and_needs_no_key(tmp_path, capsysbinary, extra):
    file = tmp_path / "longo.py"
    file.write_text(f'token = "{SECRET}"\n' + long_code(), encoding="utf-8")
    assert run([str(file), "--ver-envio", *extra]) == 0
    out, err = capsysbinary.readouterr()
    client = Blocks() if not extra else ChatOnly('{"resposta": "Nada.", "linhas": [1]}')
    assert run([str(file), *extra], client) == 0
    sent = client.sent if not extra else [client.calls[0][0]]
    texts = [messages[1]["content"] for messages in sent]
    if len(texts) > 1:
        texts = [f"--- Pedido {n} de {len(texts)} ---\n{t}" for n, t in enumerate(texts, 1)]

    def fixed(text):  # os códigos dos marcadores são sorteados a cada execução
        return re.sub(r"-[0-9a-f]{4,16}(?=[->])", "-0", text)

    assert fixed(out.decode()) == fixed("\n\n".join(texts)) and SECRET.encode() not in out
    notice = err.decode()
    assert "nada foi enviado" in notice and "Mascarados: CHAVE 1." in notice


def test_failed_block_is_an_error_but_keeps_the_rest(tmp_path, capsys):
    file = tmp_path / "longo.py"
    file.write_text(long_code(), encoding="utf-8")
    client = Blocks({2: ChatResult("{}", "m", "length", Usage(1, 1, 2))})
    assert run([str(file)], client) == 1
    out, err = capsys.readouterr()
    assert "nota 420" in out and "Pedido 2 de 3" in err
    assert "Linhas 151 a 300 sem resposta" in err and "explicação incompleta" in err


def test_question_only(source, capsys):
    client = ChatOnly('{"resposta": "Imprime.", "linhas": [4, 99]}', Usage(10, 5, 15))
    assert run([source, "--pergunta", "O que faz?", "--uso"], client) == 0
    out, err = capsys.readouterr()
    assert len(client.calls) == 1 and "Imprime." in out and "4 |     print(x)" in out
    assert "LINHA A LINHA" not in out and "não existem: 99" in err
    assert "código inteiro (4 linhas" in err and "total 15" in err


def test_empty_question_sends_nothing(source, client, capsys):
    assert run([source, "--pergunta", " "], client) == 1
    assert "Escreva a pergunta" in capsys.readouterr().err and not client.calls


@pytest.mark.parametrize("extra", [[], ["--pergunta", "O que faz?"]])
@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(source, extra, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    client = ChatOnly('{"resposta": "Imprime.", "linhas": [4]}' if extra else json.dumps(REPLY))
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    assert cli.main([source, *extra], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
