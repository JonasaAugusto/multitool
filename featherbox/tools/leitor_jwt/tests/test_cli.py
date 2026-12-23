import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli, logic
from .test_keys import jwk, pem, private_bytes
from .test_logic import b64, make
from .test_verify import SECRET, sign

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
CLAIMS = {"sub": "fulano", "nome": "João", "exp": 1_000_000_000}


def run(*args):
    return cli.main([str(arg) for arg in args])


def usage_error(capsys, *args):
    with pytest.raises(SystemExit) as info:
        run(*args)
    out, err = capsys.readouterr()
    assert info.value.code == 2 and out == ""
    return err


def pipe(monkeypatch, text):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()), "cp1252"))


@pytest.fixture
def files(tmp_path):
    """Grava os textos dados e devolve os caminhos."""

    def save(**texts):
        paths = [tmp_path / f"{name}.txt" for name in texts]
        for path, text in zip(paths, texts.values(), strict=True):
            path.write_bytes(text.encode())
        return paths if len(paths) > 1 else paths[0]

    return save


def test_read_always_says_the_signature_was_not_verified(files, capsys):
    for token in (sign("HS256", CLAIMS), make(CLAIMS, {"alg": "none"}, b""), make("texto solto")):
        assert run("ler", files(token=token + "\n")) == 0
        out, err = capsys.readouterr()
        assert out.startswith("Assinatura: não verificada\nPrazo: ") and err == ""
        assert not re.search("v[áa]lid", out, re.IGNORECASE)
        assert not any(part and part in out for part in token.split("."))


def test_read_shows_dates_header_and_content(files, capsys):
    assert run("ler", files(token=sign("HS256", CLAIMS))) == 0
    out = capsys.readouterr().out
    assert "Prazo: expirado" in out and "09/09/2001 01:46:40 UTC" in out and "expirou há" in out
    assert '    "alg": "HS256"' in out and '    "nome": "João"' in out


def test_read_as_json(files, capsys):
    text = '{"n":12345678901234567890.1234567890123,"n":1,"exp":1000000000}'
    assert run("ler", files(token=make(text)), "--json") == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["assinatura"] == "nao_verificada" and data["prazo"] == "expirado"
    assert data["cabecalho"] == {"alg": "HS256"} and data["conteudo"]["n"] == 1
    assert data["datas"][0]["campo"] == "exp" and logic.UNVERIFIED in data["avisos"]
    assert "12345678901234567890.1234567890123" in out
    assert run("ler", files(token=make("NaN")), "--json") == 0
    assert json.loads(capsys.readouterr().out)["conteudo"] == "NaN"


def test_the_three_states_and_their_codes(files, capsys):
    token = sign("RS256", CLAIMS)
    good, other, key = files(good=token, other=sign("HS256", CLAIMS), key=pem())
    wrong = files(wrong=pem("RSA3072"))
    for path, chosen_key, code, status, text in (
        (good, key, 0, "valida", "Assinatura: válida para esta chave"),
        (good, wrong, 1, "invalida", "Assinatura: INVÁLIDA"),
        (other, key, 1, "nao_verificada", "Assinatura: não verificada"),
    ):
        args = ("verificar", path, "--algoritmo", "RS256", "--chave", chosen_key)
        assert run(*args) == code
        out = capsys.readouterr().out
        assert out.startswith(text + "\n") and "Prazo: expirado" in out
        assert run(*args, "--json") == code
        data = json.loads(capsys.readouterr().out)
        assert (data["assinatura"], data["prazo"]) == (status, "expirado")
        assert data["algoritmo_escolhido"] == "RS256"


def test_refused_key_fails_without_a_result(files, capsys):
    token, key, private = files(
        token=sign("RS256"), key=json.dumps(jwk()), private=private_bytes().decode()
    )
    assert run("verificar", token, "--algoritmo", "RS256", "--chave", private) == 1
    out, err = capsys.readouterr()
    assert out == "" and "Não a cole em lugar nenhum" in err and "BEGIN" not in err
    token.write_text(sign("HS256"))
    assert run("verificar", token, "--algoritmo", "HS256", "--chave", key) == 1
    assert "forjar tokens" in capsys.readouterr().err


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
def test_secret_file_loses_only_the_last_line_break(files, capsys, ending):
    token, key = files(token=sign("HS256"), key=SECRET + ending)
    args = ("verificar", token, "--algoritmo", "HS256", "--chave", key)
    assert run(*args) == 0
    key.write_bytes(f"{SECRET}\n\n".encode())
    assert run(*args) == 1
    capsys.readouterr()


def test_base64_secret(files, capsys):
    token, key = files(token=sign("HS256"), key=b64(SECRET))
    args = ("verificar", token, "--algoritmo", "HS256", "--chave", key)
    assert run(*args) == 1
    assert run(*args, "--segredo-base64") == 0
    capsys.readouterr()


def test_secret_typed_in_the_terminal(files, monkeypatch, capsys):
    token = files(token=sign("HS256"))
    args = ("verificar", token, "--algoritmo", "HS256", "--pedir-segredo")
    pipe(monkeypatch, "")
    assert "precisa de um terminal" in usage_error(capsys, *args)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: SECRET)
    assert run(*args) == 0
    assert SECRET not in "".join(capsys.readouterr())


def test_token_from_standard_input(files, monkeypatch, capsys):
    key = files(key=SECRET)
    for command in (["ler", "-"], ["verificar", "-", "--algoritmo", "HS256", "--chave", key]):
        pipe(monkeypatch, "\ufeffBearer " + sign("HS256") + "\r\n")
        assert run(*command) == 0
    capsys.readouterr()


@pytest.mark.parametrize("header", ['{"alg":"HS256"}', '{ "alg":"HS256"}', '{\n  "alg":"HS256"}'])
def test_token_as_argument_is_refused_without_repeating_it(header, files, capsys):
    token = make(CLAIMS, header)
    path = files(token=token)
    for args in (
        ["ler", token],
        [token],
        ["ler", f"Bearer {token}"],
        ["ler", f'"{token}"'],
        ["ler", token.split(".")[0]],
        ["ler", path, token],
        ["ler", path, f"--token={token}"],
        ["verificar", path, "--algoritmo", token, "--chave", path],
        ["verificar", path, "--algoritmo", "HS256", "--chave", token],
    ):
        err = usage_error(capsys, *args)
        assert "parece ser um token" in err and "histórico" in err
        assert not any(part in err for part in token.split("."))


def test_usage_errors_never_repeat_what_was_typed(files, capsys):
    path = files(token=sign("HS256"))
    secret = "minha-senha-ficticia"
    verify = ["verificar", path, "--algoritmo", "HS256"]
    for args in (
        [secret],
        ["ler", path, secret],
        ["ler", path, f"--json={secret}"],
        [*verify, "--segredo", secret],
        [*verify, "--segredo-base64", secret, "--pedir-segredo"],
        ["verificar", path, "--algoritmo", secret, "--chave", path],
        [*verify, "--chave", path, "--pedir-segredo", secret],
    ):
        assert secret not in usage_error(capsys, *args)
    for args in (["ler", secret], [*verify, "--chave", secret]):  # segredo no lugar do arquivo
        assert run(*args) == 1
        out, err = capsys.readouterr()
        assert out == "" and secret not in err and "Não foi possível abrir" in err


def test_algorithm_is_required_and_not_suggested(files, capsys):
    path = files(token=sign("HS256"))
    err = usage_error(capsys, "verificar", path, "--chave", path)
    assert "faltam argumentos: --algoritmo" in err
    usage_error(capsys, "verificar", path, "--algoritmo", "none", "--chave", path)


def test_options_that_do_not_go_together(files, capsys):
    path = files(token=sign("RS256"))
    verify = ["verificar", path, "--algoritmo", "RS256"]
    assert "só servem para HS256" in usage_error(capsys, *verify, "--pedir-segredo")
    assert "só servem" in usage_error(capsys, *verify, "--chave", path, "--segredo-base64")
    err = usage_error(capsys, "verificar", "-", "--algoritmo", "RS256", "--chave", "-")
    assert "entrada padrão" in err


def test_output_file(files, tmp_path, capsys):
    token, key = files(token=sign("HS256"), key=SECRET)
    target = tmp_path / "saida.json"
    assert run("ler", token, "--json", "--saida", target) == 0
    assert json.loads(target.read_bytes())["assinatura"] == "nao_verificada"
    assert run("ler", token, "--saida", target) == 1
    verify = ["verificar", token, "--algoritmo", "HS256", "--chave", key]
    for source in (token, key):  # o token e a chave nunca são trocados pelo resultado
        before = source.read_bytes()
        assert run(*verify, "--saida", source, "--substituir") == 1
        assert source.read_bytes() == before
    capsys.readouterr()


def test_bad_files(files, tmp_path, capsys):
    big = files(big="A" * (logic.MAX_TOKEN + 10))
    binary = tmp_path / "binario"
    binary.write_bytes(b"\xff\xfe\x00")
    for path, text in (
        (big, "256 KB"),
        (binary, "UTF-8"),
        (tmp_path, "Não foi possível abrir"),
        (files(bad="a.b"), "aqui há 2"),
    ):
        assert run("ler", path) == 1
        assert text in capsys.readouterr().err


def test_real_process(files):
    def process(*args, data=b""):
        command = [sys.executable, "-m", cli.__name__, *map(str, args)]
        return subprocess.run(command, input=data, capture_output=True, cwd=ROOT, timeout=60)

    token = sign("HS256", CLAIMS)
    result = process("ler", "-", data=token.encode())
    assert result.returncode == 0 and "Assinatura: não verificada" in result.stdout.decode()
    assert "João" in result.stdout.decode() and result.stderr == b""
    result = process(
        "verificar",
        "-",
        "--algoritmo",
        "HS256",
        "--chave",
        files(key=SECRET + "x"),
        data=token.encode(),
    )
    assert result.returncode == 1 and "INVÁLIDA" in result.stdout.decode()
    result = process("ler", token)
    assert result.returncode == 2 and token.split(".")[1].encode() not in result.stderr
    text = process("verificar", "--help").stdout.decode()
    assert "histórico" in text and "Nada sai do computador" in " ".join(text.split())
