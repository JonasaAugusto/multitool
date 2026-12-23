import io
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_fetch import PUBLIC, respond
from .test_logic import ChatOnly, make_pdf

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "edital.pdf"
    file.write_bytes(make_pdf())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(usage=Usage(10, 5, 15))


def network(handler):
    async def resolve(host, port):
        return ["10.0.0.5"] if host == "interno.test" else [PUBLIC]

    return {"resolver": resolve, "transport": httpx.MockTransport(handler)}


def no_network(request):
    raise AssertionError("não deveria usar a rede")


def test_summarizes_a_pdf(source, client, capsysbinary):
    assert cli.main([source, "--foco", "prazos", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    text = out.decode("utf-8")
    assert text.startswith("# Edital de exemplo\n\nFonte: edital.pdf\n") and "- ponto A" in text
    assert err.decode("utf-8") == "Tokens: entrada 10, saída 5, total 15\n"
    messages, model, _, _ = client.calls[0]
    assert "documento de teste" in messages[1]["content"] and model == "outro"
    assert "Priorize: prazos" in messages[1]["content"]


def test_summarizes_a_page(client, capsys):
    def site(request):
        return respond(body="<h1>Olá</h1>".encode(), content_type="text/html; charset=utf-8")

    assert cli.main(["--url", "site.test/a?token=x"], client, **network(site)) == 0
    assert "Fonte: https://site.test/a\n" in capsys.readouterr().out
    assert "Olá" in client.calls[0][0][1]["content"]


@pytest.mark.parametrize("url", ["http://localhost/", "http://10.0.0.1", "interno.test"])
def test_internal_addresses_are_refused(url, client, capsys):
    assert cli.main(["--url", url], client, **network(no_network)) == 1
    out, err = capsys.readouterr()
    assert out == "" and "bloqueados" in err and not client.calls


def test_only_text_needs_no_key(source, client, monkeypatch, capsysbinary):
    assert cli.main([source, "--so-texto"]) == 0
    assert capsysbinary.readouterr() == (b"Conteudo do documento de teste\n", b"")
    data = io.BytesIO("ação\x1b[31m".encode())
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(data, "cp1252"))
    assert cli.main(["-", "--so-texto"], client) == 0
    assert capsysbinary.readouterr().out.decode("utf-8") == "ação[31m\n"
    assert not client.calls


def test_missing_key(source):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, source], capture_output=True, cwd=ROOT, timeout=60
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def test_missing_key_is_noticed_before_the_download(capsys):
    assert cli.main(["--url", "site.test"], **network(no_network)) == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


def test_truncated_content_warns(tmp_path, client, capsys):
    file = tmp_path / "a.txt"
    file.write_bytes(b"a" * (logic.MAX_TEXT_CHARS + 1))
    assert cli.main([str(file)], client) == 0
    assert "só o início" in capsys.readouterr().err


def test_input_errors_send_nothing(tmp_path, source, client, capsys):
    broken, empty = tmp_path / "ruim.pdf", tmp_path / "vazio.txt"
    broken.write_bytes(b"lixo")
    empty.write_bytes(b" \n")
    cases = (
        ([str(broken)], "ler o PDF"),
        ([str(empty)], "Não encontrei texto"),
        ([str(tmp_path / "nada.pdf")], "abrir o arquivo"),
        ([source, "--foco", "x" * (logic.MAX_FOCUS_CHARS + 1)], "Foco longo demais"),
    )
    for args, expected in cases:
        assert cli.main(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "resumo.md"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([source, "--saida", str(target), "--substituir"], client) == 0
    assert "ponto A" in target.read_text("utf-8") and capsys.readouterr().out == ""


def test_bad_reply(source, capsys):
    assert cli.main([source], ChatOnly("não é json")) == 1
    assert "JSON" in capsys.readouterr().err


def test_usage_errors_and_help(source, capsys):
    for args in ([], [source, "--url", "site.test"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(args)
        assert stop.value.code == 2
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "DEEPSEEK_API_KEY" in text
