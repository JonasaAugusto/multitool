import io
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from featherbox_kit import cli_ai, deepseek
from featherbox_kit.ai import AuthError, Usage

from .. import cli
from .test_logic import CPF, LOSSY, LOSSY_REPLY, PRIVATE, REPLY, SECRET, TEXT, ChatOnly

FIXED = REPLY["texto_corrigido"]
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
KEY = "chave-que-nao-pode-aparecer"


def run(args, client=None):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "texto.md"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))


def test_prints_only_the_text(source, client, capsysbinary):
    assert run([source, "--objetivo", "README"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == f"{FIXED}\n".encode() and err == b""
    sent = client.calls[0][0][1]["content"]
    assert TEXT in sent and "README" in sent


def test_standard_input(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro"], client) == 0
    assert capsysbinary.readouterr().out == f"{FIXED}\n".encode()
    assert TEXT in client.calls[0][0][1]["content"] and client.calls[0][1] == "outro"


def test_changes_and_usage_go_to_stderr(source, client, capsysbinary):
    assert run([source, "--mudancas", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == f"{FIXED}\n".encode()
    text = err.decode("utf-8")
    assert "“Nos” → “Nós”" in text and "Confirme o horário." in text
    assert "entrada 10, saída 5, total 15" in text


@pytest.fixture
def lossy(tmp_path):
    file = tmp_path / "perda.md"
    file.write_text(LOSSY, "utf-8")
    return str(file), ChatOnly(json.dumps(LOSSY_REPLY))


def test_lossy_reply_prints_the_safe_text_and_warns(lossy, capsysbinary):
    file, client = lossy
    assert run([file], client) == 0
    out, err = (part.decode("utf-8") for part in capsysbinary.readouterr())
    assert "O prazo é 10/01 e a multa é de R$ 5.000,00." in out and "Não envie" in out
    assert out.startswith("Nós vamos à reunião.")
    assert "encolheu de 88 para 39" in err and "--aceitar-tudo" in err
    assert "fora do texto: 1" in err and "“Nos” → “Nós”" not in err


def test_accept_all_writes_the_reply_and_still_warns(lossy, capsysbinary):
    file, client = lossy
    assert run([file, "--aceitar-tudo", "--mudancas"], client) == 0
    out, err = (part.decode("utf-8") for part in capsysbinary.readouterr())
    assert out == LOSSY_REPLY["texto_corrigido"] + "\n"
    assert err.count("encolheu de 88 para 39") == 1 and "Aceitas mesmo com risco" in err
    assert "ora do texto" not in err


def test_identical_reply(source, capsysbinary):
    assert run([source], ChatOnly(json.dumps({"texto_corrigido": TEXT}))) == 0
    assert capsysbinary.readouterr() == (f"{TEXT}\n".encode(), b"")


def test_original_is_never_overwritten(lossy, capsys):
    file, client = lossy
    assert run([file, "--saida", file, "--substituir", "--aceitar-tudo"], client) == 1
    assert Path(file).read_text("utf-8") == LOSSY and not client.calls
    assert "original" in capsys.readouterr().err


def test_output_file(source, client, tmp_path, capsysbinary):
    target = tmp_path / "novo.md"
    assert run([source, "--saida", str(target)], client) == 0
    assert target.read_bytes() == f"{FIXED}\n".encode()
    assert capsysbinary.readouterr().out == b""


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "novo.md"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_text("utf-8") == f"{FIXED}\n"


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
    target = tmp_path / "novo.md"
    assert run([source, "--saida", str(target)], ChatOnly('{"a": 1}')) == 1
    assert "formato inesperado" in capsys.readouterr().err and not target.exists()


def test_missing_key(source):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, source], capture_output=True, cwd=ROOT, timeout=60
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def test_default_client_uses_the_environment(source, monkeypatch, capsys):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:9/")
    used = []

    async def refuse(self, *_args, **_options):
        used.append((self.base_url, self._api_key()))
        raise AuthError("Chave da DeepSeek inválida.")

    monkeypatch.setattr(deepseek.DeepSeekClient, "chat", refuse)
    assert run([source]) == 1
    out, err = capsys.readouterr()
    assert used == [("http://127.0.0.1:9", KEY)]
    assert "inválida" in err and KEY not in out + err


def test_insecure_address_is_refused(source, monkeypatch, capsys):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://exemplo.com")
    assert run([source]) == 1
    err = capsys.readouterr().err
    assert "HTTPS" in err and KEY not in err


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "DEEPSEEK_API_KEY" in text


@pytest.fixture
def private(tmp_path):
    file = tmp_path / "privado.txt"
    file.write_text(PRIVATE, "utf-8")
    return str(file)


def test_preview_sends_nothing_and_needs_no_key(private, client, capsysbinary):
    assert run([private, "--ver-envio"]) == 0  # sem cliente e sem chave
    out, err = (part.decode("utf-8") for part in capsysbinary.readouterr())
    assert "Nos vamos a reunião." in out and "[[CPF-" in out
    assert CPF not in out + err and SECRET not in out + err
    assert "nada foi enviado" in err and "revisor de português" in err
    assert run([private, "--ver-envio"], client) == 0 and not client.calls


def test_mask_can_be_turned_off_for_personal_data(private, client, capsys):
    assert run([private, "--ver-envio", "--sem-mascara"]) == 0
    out = capsys.readouterr().out
    assert CPF in out and SECRET not in out
    run([private], client)
    run([private, "--sem-mascara"], client)
    masked, released = (call[0][1]["content"] for call in client.calls)
    assert CPF not in masked and CPF in released and SECRET not in masked + released


def test_usage_shows_the_cost_when_the_price_is_known(source, capsys):
    class Priced(ChatOnly):
        async def chat(self, messages, **options):
            return replace(await super().chat(messages, **options), model="deepseek-flash")

    assert run([source, "--uso"], Priced(json.dumps(REPLY), Usage(10, 5, 15))) == 0
    err = capsys.readouterr().err
    assert "total 15" in err and "Custo" in err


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
