import io
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ai import AIConnectionError, ChatResult, Usage

from .. import cli, logic

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
EML = (
    "From: Aviso <a@exemplo.xyz>\r\nSubject: \x1b[31mOi\u202e\r\nContent-Type: text/html\r\n\r\n"
    '<a href="http://exemplo.top/a">www.banco.com.br</a>'
).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    connect = socket.socket.connect

    def local_only(self, address):
        # no Windows, o laço do asyncio liga dois sockets dele mesmo
        assert address[0] == "127.0.0.1", "tentou usar a rede"
        return connect(self, address)

    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", local_only)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def run(capfdbinary):
    def call(*args, client=None):
        code = cli.main([str(arg) for arg in args], client)
        output = capfdbinary.readouterr()
        return code, output.out.decode(), output.err.decode()

    return call


def test_link(run):
    code, out, err = run("http://banco.com.br.exemplo.xyz/entrar")
    assert (code, err) == (0, "")
    assert out.startswith("Resultado: Muito suspeito\n")
    assert "Quem controla o link: exemplo.xyz" in out
    assert "http://" not in out and "hxxp://banco" in out


def test_no_finding_is_not_a_guarantee(run):
    code, out, _ = run("exemplo.com.br")
    assert code == 0 and "NÃO significa que é seguro" in out and "Limites:" in out


def test_email_has_no_raw_characters_nor_links(run, tmp_path):
    file = tmp_path / "golpe.eml"
    file.write_bytes(EML)
    code, out, _ = run("--eml", file)
    assert code == 0 and "mostra banco.com.br, leva a exemplo.top" in out
    assert "http://" not in out and out.replace("\n", "").isprintable()


def test_json_in_a_file(run, tmp_path):
    target = tmp_path / "saida.json"
    assert run("bit.ly/a", "--json", "--saida", target)[:2] == (0, "")
    data = json.loads(target.read_text("utf-8"))
    assert (data["verdict"], data["domain"]) == (logic.SOME, "bit.ly")
    assert data["findings"][0]["code"] == "shortener" and data["advice"] and data["limits"]
    code, _, err = run("bit.ly/a", "--saida", target)
    assert code == 1 and "já existe" in err


@pytest.mark.parametrize("data", [EML, "http://127.1/ação".encode()])
def test_standard_input(run, monkeypatch, data):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), "utf-8"))
    code, out, _ = run(*(["--eml", "-"] if data is EML else ["-"]))
    assert code == 0 and "Muito suspeito" in out


def test_failures(run, tmp_path):
    big = tmp_path / "grande.eml"
    with big.open("wb") as file:
        file.truncate(logic.MAX_BYTES * 4)
    for args, text in (
        (["--eml", big], "25 MB"),
        (["--eml", tmp_path / "falta.eml"], "não foi possível ler"),
        (["duas palavras"], "sem outras palavras"),
        ([""], "Informe o endereço"),
    ):
        code, out, err = run(*args)
        assert (code, out) == (1, "") and text in err


@pytest.mark.parametrize(
    "args", [[], ["a.com", "--eml", "b"], ["--ia", "a.com"], ["--confirmo-envio", "a.com"]]
)
def test_wrong_usage(args, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)  # no pytest, a entrada padrão não é um terminal
    assert stop.value.code == 2


def test_real_process_without_qt():
    code = f"import sys; from {PACKAGE} import cli; c=cli.main(['x.com']); " + (
        "sys.exit(c or 'PySide6' in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0 and "Nenhum indício encontrado" in result.stdout.decode()


class FakeAI:
    def __init__(self, reply='{"nivel": 3, "motivos": ["Pede pressa"], "perguntas": ["Existe?"]}'):
        self.reply, self.sent = reply, []

    async def chat(self, messages, **options):
        self.sent.append((messages, options))
        if isinstance(self.reply, BaseException):
            raise self.reply
        return ChatResult(self.reply, usage=Usage(3, 2, 5))


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def typed(monkeypatch):
    return lambda text: monkeypatch.setattr(sys, "stdin", Terminal(text))


@pytest.fixture(autouse=True)
def no_real_client(monkeypatch):
    def refuse(*args):
        raise AssertionError("criou o cliente de IA")

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr("featherbox_kit.cli_ai.deepseek_client", refuse)


def test_ai_receives_what_was_shown_after_the_word(run, typed):
    client = FakeAI()
    typed("enviar\n")
    code, out, err = run("https://exemplo.com/?cpf=12345678909", "--ia", "--uso", client=client)
    assert code == 0 and "total 5" in err
    sent = client.sent[0][0][1]["content"].split("\n", 1)[1].rsplit("\n", 1)[0]
    assert sent in err.replace("\r\n", "\n") and "12345678909" not in err + sent
    assert out.startswith(f"Resultado: {logic.NOTHING}\n")
    assert f"Grau somando as duas análises: {logic.STRONG}" in out and "- Pede pressa" in out


@pytest.mark.parametrize("answer", ["", "\n", "sim\n", "não enviar\n"])
def test_any_other_answer_sends_nothing(run, typed, answer):
    client = FakeAI()
    typed(answer)
    code, out, err = run("exemplo.com", "--ia", client=client)
    assert (code, client.sent) == (0, []) and "Nada foi enviado." in err
    assert out.startswith("Resultado:") and "IA" not in out


def test_secret_is_neither_asked_nor_sent(run, typed, tmp_path):
    file = tmp_path / "a.eml"
    file.write_bytes(b"From: a@b.com\r\n\r\nSua senha: Abc12345")
    client = FakeAI()
    typed("enviar\n")
    code, out, err = run("--eml", file, "--ia", client=client)
    assert (code, client.sent) == (1, []) and out.startswith("Resultado:")
    assert "senha ou token" in err and "Digite" not in err and "Abc12345" not in out + err


@pytest.mark.parametrize("reply", [AIConnectionError("Sem conexão."), "{}", '{"nivel": 7}'])
def test_local_result_survives_an_ai_failure(run, reply):
    code, out, err = run("bit.ly/a", "--ia", "--confirmo-envio", client=FakeAI(reply))
    assert code == 1 and "Sem a opinião da IA: " in err
    assert out.startswith(f"Resultado: {logic.SOME}\n") and "Limites:" in out


def test_local_result_survives_an_interruption(run):
    code, out, _ = run("bit.ly/a", "--ia", "--confirmo-envio", client=FakeAI(KeyboardInterrupt()))
    assert code and out.startswith(f"Resultado: {logic.SOME}\n")


def test_json_keeps_both_grades(run):
    reply = '{"nivel": 0, "motivos": ["É seguro"], "perguntas": []}'
    code, out, _ = run("http://127.1/a", "--ia", "--confirmo-envio", "--json", client=FakeAI(reply))
    data = json.loads(out)
    assert code == 0 and "text" not in data
    assert data["verdict"] == data["ai"]["combined_verdict"] == logic.STRONG
    assert data["ai"]["reasons"] == [] and data["ai"]["verdict"] == logic.NOTHING


def test_missing_key_does_not_ask(run, typed, monkeypatch):
    monkeypatch.undo()
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    typed("enviar\n")
    code, out, err = run("bit.ly/a", "--ia")
    assert code == 1 and "DEEPSEEK_API_KEY" in err and "Digite" not in err
    assert out.startswith("Resultado:")
