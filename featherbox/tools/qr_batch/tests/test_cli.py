import io
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli, logic, payloads
from .test_logic import BCB_EXAMPLE, UUID

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
SECRET = r"s:e,n\ha-123"
PIX = ["pix", "--chave", UUID, "--nome", "Fulano de Tal", "--cidade", "BRASILIA"]


def run(*args):
    return cli.main([str(arg) for arg in args])


def run_process(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        input=data,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )


def pipe(monkeypatch, text):
    stream = io.TextIOWrapper(io.BytesIO(text.encode()), "cp1252")
    monkeypatch.setattr(sys, "stdin", stream)


def test_pix_matches_the_central_bank_example(tmp_path, capsysbinary):
    assert run(*PIX, "--formato", "texto") == 0
    out, err = capsysbinary.readouterr()
    assert out.decode() == BCB_EXAMPLE and "app do banco" in err.decode()
    target = tmp_path / "pix.png"
    assert run(*PIX, "--saida", target) == 0
    assert target.read_bytes() == logic.render(BCB_EXAMPLE)


def test_pix_options(capsysbinary):
    options = ["--valor", "R$ 1.234,5", "--txid", "PEDIDO42", "--descricao", "Camisa nº 2"]
    args = ["pix", "--chave", "11912345678", "--tipo-chave", "telefone", "--nome", "João"]
    assert run(*args, "--cidade", "São Paulo", *options, "--formato", "texto") == 0
    expected = payloads.pix(
        "+5511912345678",
        "João",
        "São Paulo",
        amount="1234,50",
        txid="PEDIDO42",
        description="Camisa nº 2",
    )
    assert capsysbinary.readouterr().out.decode() == expected


def test_vcard_with_every_field(tmp_path):
    values = {
        "nome": "Ana Maria Souza",
        "telefone": "+55 11 90000-0000",
        "email": "ana@exemplo.com",
        "empresa": "A; B, C",
        "cargo": "Direção",
        "site": "https://exemplo.com",
        "endereco": "Rua Exemplo, 1",
        "nota": "Olá",
    }
    args = [text for name, value in values.items() for text in (f"--{name}", value)]
    target = tmp_path / "contato.svg"  # o formato vem da extensão
    assert run("vcard", *args, "--correcao", "q", "--tamanho", 3, "--saida", target) == 0
    expected = logic.render(logic.build("vcard", values), "svg", error="q", scale=3)
    assert target.read_bytes() == expected


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
def test_wifi_password_from_standard_input(monkeypatch, capsysbinary, ending):
    pipe(monkeypatch, SECRET + ending)
    assert run("wifi", "--ssid", "Casa", "--oculta", "--senha-da-entrada") == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.render(payloads.wifi("Casa", SECRET, hidden=True)) and err == b""


def test_wifi_password_typed_in_the_terminal(monkeypatch, capsysbinary):
    replies = iter([SECRET, "curta"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(replies))
    args = ["wifi", "--ssid", "Casa", "--seguranca", "WPA", "--pedir-senha"]
    assert run(*args) == 0
    out, err = capsysbinary.readouterr()
    assert out == logic.render(payloads.wifi("Casa", SECRET)) and err == b""
    assert run(*args) == 1
    out, err = capsysbinary.readouterr()
    assert out == b"" and b"8 a 63" in err and b"curta" not in err


def test_open_network(capsysbinary):
    assert run("wifi", "--ssid", "Livre", "--seguranca", "nopass") == 0
    expected = logic.render(payloads.wifi("Livre", security="nopass"))
    assert capsysbinary.readouterr().out == expected


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["wifi", "--ssid", "Casa"],  # não vira rede aberta em silêncio
        ["wifi", "--ssid", "Casa", "--senha", "12345678"],
        ["wifi", "--ssid", "Casa", "--pedir-senha", "--senha-da-entrada"],
        ["wifi", "--ssid", "Casa", "--pedir-senha"],
        ["vcard"],
        ["vcard", "--nome", "Ana", "--formato", "texto"],
        ["pix", "--chave", UUID, "--nome", "Fulano"],
    ],
)
def test_usage_errors(monkeypatch, args):
    pipe(monkeypatch, "")
    with pytest.raises(SystemExit) as stop:
        run(*args)
    assert stop.value.code == 2


def test_errors_write_nothing(tmp_path, capsys):
    target = tmp_path / "qr.png"
    for args, expected in (
        ([*PIX, "--valor", "1.234"], "ambíguo"),
        ([*PIX, "--tamanho", 0], "tamanho"),
        (["vcard", "--nome", "Ana", "--email", "x"], "E-mail"),
    ):
        assert run(*args, "--saida", target) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
        assert not target.exists()


def test_existing_file_needs_permission(tmp_path, capsys):
    target = tmp_path / "qr.png"
    target.write_text("meu")
    assert run(*PIX, "--saida", target) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_text() == "meu"
    assert run(*PIX, "--saida", target, "--substituir") == 0
    assert target.read_bytes().startswith(b"\x89PNG")


def test_process():
    args = ["wifi", "--ssid", "Café", "--formato", "svg", "--senha-da-entrada"]
    done = run_process(*args, data="ação-12345\n".encode())
    assert done.returncode == 0, done.stderr.decode()
    assert done.stdout == logic.render(payloads.wifi("Café", "ação-12345"), "svg")
    done = run_process(*args, data=b"\xff\xfe")
    assert done.returncode == 1 and b"UTF-8" in done.stderr and b"Traceback" not in done.stderr
