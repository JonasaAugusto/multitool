import io
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli, logic

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
EML = (
    "From: Aviso <a@exemplo.xyz>\r\nSubject: \x1b[31mOi\u202e\r\nContent-Type: text/html\r\n\r\n"
    '<a href="http://exemplo.top/a">www.banco.com.br</a>'
).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def run(capfdbinary):
    def call(*args):
        code = cli.main([str(arg) for arg in args])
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


@pytest.mark.parametrize("args", [[], ["a.com", "--eml", "b"], ["--ia", "a.com"]])
def test_wrong_usage(args, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2


def test_real_process_without_qt():
    code = f"import sys; from {PACKAGE} import cli; c=cli.main(['x.com']); " + (
        "sys.exit(c or 'PySide6' in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0 and "Nenhum indício encontrado" in result.stdout.decode()
