"""Nenhum teste usa a internet: a consulta é trocada por uma resposta pronta."""

import getpass
import io
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from .. import cli, logic

SECRET = "segredo-ficticio-1"
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture
def asked(monkeypatch):
    """Senhas consultadas; mude ``asked.result`` para trocar a resposta."""

    class Asked(list):
        result = logic.Result(logic.State.NOT_FOUND)

    seen = Asked()

    async def check(password):
        logic.split_hash(password)
        seen.append(password)
        return seen.result

    monkeypatch.setattr(logic, "check", check)
    return seen


@pytest.fixture
def typed(monkeypatch):
    def answer(password):
        monkeypatch.setattr(sys, "stdin", io.StringIO())
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(getpass, "getpass", lambda prompt: password)

    return answer


def piped(monkeypatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), "utf-8"))


@pytest.mark.parametrize(
    ("result", "code", "words"),
    [
        (logic.Result(logic.State.FOUND, 3), 3, ["vazada: ", "3 vezes"]),
        (logic.Result(logic.State.FOUND, 1), 3, ["vazada: ", "1 vez "]),
        (logic.Result(logic.State.NOT_FOUND), 0, ["não encontrada: ", "não garante"]),
        (
            logic.Result(logic.State.UNVERIFIED, reason="Sem rede."),
            1,
            ["não verificada: Sem rede.", "não quer dizer que a senha seja segura"],
        ),
    ],
)
def test_states_and_exit_codes(asked, typed, capsys, result, code, words):
    asked.result = result
    typed(SECRET)
    assert cli.main([]) == code
    out, err = capsys.readouterr()
    assert all(word in out for word in words)
    assert asked == [SECRET] and SECRET not in out + err


@pytest.mark.parametrize(
    "argv",
    [
        [SECRET],
        ["--senha", SECRET],
        [f"--senha={SECRET}"],
        [f"--entrada-padrao={SECRET}"],
        [f"--{SECRET}"],
        ["--", SECRET],
        ["--entrada-padrao", SECRET],
    ],
)
def test_password_as_argument_is_refused_without_repeating_it(asked, capsys, argv):
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    out, err = capsys.readouterr()
    assert caught.value.code == 2 and SECRET not in out + err
    assert "histórico" in err and asked == []


@pytest.mark.parametrize(
    ("data", "password"),
    [
        (b" com espaco \r\noutra linha\n", " com espaco "),
        ("fictícia".encode(), "fictícia"),
        ("\ufefffictícia\n".encode(), "fictícia"),
    ],
)
def test_first_line_of_standard_input(asked, monkeypatch, data, password):
    piped(monkeypatch, data)
    assert cli.main(["--entrada-padrao"]) == 0
    assert asked == [password]


@pytest.mark.parametrize("data", [b"", b"\n", b"segredo-\xff\n"])
def test_unusable_standard_input_is_a_failure(asked, monkeypatch, capsys, data):
    piped(monkeypatch, data)
    assert cli.main(["--entrada-padrao"]) == 1
    out, err = capsys.readouterr()
    assert asked == [] and out == "" and "segredo" not in err and err.startswith("Erro: ")


def test_emoji_split_by_the_windows_terminal_is_joined(asked, typed):
    typed("a\ud83d\ude00")
    assert cli.main([]) == 0
    assert asked == ["a\U0001f600"]


def test_without_a_terminal_it_does_not_ask(asked, monkeypatch, capsys):
    piped(monkeypatch, SECRET.encode())
    with pytest.raises(SystemExit) as caught:
        cli.main([])
    assert caught.value.code == 2 and "--entrada-padrao" in capsys.readouterr().err
    assert asked == []


def test_terminal_that_would_show_the_password_is_refused(asked, typed, monkeypatch, capsys):
    typed("")

    def visible(prompt):
        warnings.warn("eco", getpass.GetPassWarning, stacklevel=2)
        return SECRET

    monkeypatch.setattr(getpass, "getpass", visible)
    assert cli.main([]) == 1
    assert asked == [] and "sem mostrar" in capsys.readouterr().err


def test_help_tells_what_leaves_the_computer():
    done = subprocess.run(
        [sys.executable, "-m", f"{PACKAGE}.cli", "--help"],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0
    for words in ("5 primeiros caracteres", "api.pwnedpasswords.com", "histórico", "3 vazada"):
        assert words in done.stdout
