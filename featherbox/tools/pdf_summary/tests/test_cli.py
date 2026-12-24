import io
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from featherbox_kit.ai import Usage

from .. import cli, digest, logic, spending
from .test_blocks import make_document
from .test_digest import FACTS, Scripted, honest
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


class Terminal(io.StringIO):
    def isatty(self):
        return True


def sent_texts(client):
    return [messages[1]["content"] for messages, *_ in client.calls]


@pytest.fixture
def five(monkeypatch):
    """Um PDF de cinco páginas, uma por pedido, sem abrir o processo de leitura."""
    document = make_document(*FACTS)
    monkeypatch.setattr(cli.source.pages, "read_pdf", lambda *a, **k: document)
    split = digest.split_blocks
    monkeypatch.setattr(digest, "split_blocks", lambda pages: split(pages, 200))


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
    assert (
        cli.main([source, "--foco", "prazos", "--modelo", "outro", "--uso", "--sim"], client) == 0
    )
    out, err = capsysbinary.readouterr()
    text = out.decode("utf-8")
    assert text.startswith("# Edital de exemplo\n\nFonte: edital.pdf\n") and "- ponto A" in text
    assert "sem trecho que comprove" in text
    assert "Enviando 1 pedido." in err.decode("utf-8")
    assert "Tokens: entrada 10, saída 5, total 15\n" in err.decode("utf-8")
    messages, model, _, options = client.calls[0]
    assert options["max_tokens"] == spending.MAX_REPLY
    assert "documento de teste" in messages[1]["content"] and model == "outro"
    assert "Priorize: prazos" in messages[1]["content"]


def test_summarizes_a_page(client, capsys):
    def site(request):
        return respond(body="<h1>Olá</h1>".encode(), content_type="text/html; charset=utf-8")

    args = ["--url", "site.test/a?token=x", "--sim"]
    assert cli.main(args, client, **network(site)) == 0
    assert "Fonte: https://site.test/a\n" in capsys.readouterr().out
    assert "Olá" in client.calls[0][0][1]["content"]


@pytest.mark.parametrize("url", ["http://localhost/", "http://10.0.0.1", "interno.test"])
def test_internal_addresses_are_refused(url, client, capsys):
    assert cli.main(["--url", url, "--sim"], client, **network(no_network)) == 1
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
    assert cli.main([str(file), "--sim"], client) == 0
    assert "só os primeiros" in capsys.readouterr().err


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
        assert cli.main([*args, "--sim"], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "resumo.md"
    target.write_text("meu")
    assert cli.main([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    args = [source, "--saida", str(target), "--substituir", "--sim"]
    assert cli.main(args, client) == 0
    assert "ponto A" in target.read_text("utf-8") and capsys.readouterr().out == ""


def test_bad_reply(source, capsys):
    assert cli.main([source, "--sim"], ChatOnly("não é json")) == 1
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


def test_nothing_leaves_without_a_terminal_or_sim(source, client, capsys):
    assert cli.main([source], client) == 1
    out, err = capsys.readouterr()
    assert out == "" and "nada foi enviado" in err and "--sim" in err and not client.calls


@pytest.mark.parametrize("answer", ["", "\n", "n\n", "talvez\n"])
def test_only_a_clear_yes_sends(source, client, monkeypatch, capsys, answer):
    monkeypatch.setattr(sys, "stdin", Terminal(answer))
    assert cli.main([source], client) == 1
    assert "não confirmado" in capsys.readouterr().err and not client.calls


@pytest.mark.parametrize("options", [[], ["--sem-mascara"]])
def test_confirmed_text_is_what_leaves(tmp_path, client, monkeypatch, capsys, options):
    file = tmp_path / "a.txt"
    secret = "Abc" + "12345!"
    file.write_text(f"Contato ana@exemplo.com.br, senha: {secret} \x1b[8mfim", "utf-8")
    monkeypatch.setattr(sys, "stdin", Terminal("s\n"))
    assert cli.main([str(file), *options], client) == 0
    err = capsys.readouterr().err
    (sent,) = sent_texts(client)
    assert cli._visible(sent) in err and cli._visible(client.calls[0][0][0]["content"]) in err
    assert "\x1b" not in err and "\\u001b[8m" in err
    assert secret not in sent and ("ana@exemplo.com.br" in sent) == bool(options)
    assert "1 pedido" in err and "Custo máximo estimado: até US$" in err


def test_preview_only(source, client, capsysbinary, tmp_path):
    assert cli.main([source, "--ver-envio", "--foco", "prazos"]) == 0
    out, err = capsysbinary.readouterr()
    text = out.decode("utf-8")
    assert "documento de teste" in text and "Priorize: prazos" in text
    assert "nada foi enviado" in err.decode("utf-8") and "Custo máximo" in err.decode("utf-8")


def test_missing_part_gives_partial_result_and_code_1(five, source, capsys):
    client = Scripted(lambda text: "ruim" if "cláusula 3" in text else honest(text))
    assert cli.main([source, "--sim"], client) == 1
    out, err = capsys.readouterr()
    assert out.count("## Página") == 4 and "Ficaram de fora: página 3" in out
    assert "Enviando 5 pedidos." in err and "4 de 5 partes prontas" in err


def test_interrupted_keeps_what_arrived(five, source, capsys):
    def answer(text):
        if "cláusula 3" in text:
            raise KeyboardInterrupt
        return honest(text)

    client = Scripted(answer)
    assert cli.main([source, "--sim"], client) == 1
    out, err = capsys.readouterr()
    assert out.count("## Página") == 2 and "Cancelado" in err and len(client.calls) == 3
