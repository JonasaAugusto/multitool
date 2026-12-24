import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import ChatResult, Usage

from .. import cli, explain, logic
from .test_logic import _image

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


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


@pytest.fixture
def pair(tmp_path):
    """Grava os dois conteúdos e devolve os caminhos."""

    def write(left, right):
        paths = tmp_path / "a.txt", tmp_path / "b.txt"
        for path, content in zip(paths, (left, right), strict=True):
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return paths

    return write


# -- texto ------------------------------------------------------------------
def test_text_different_equal_and_error(pair, tmp_path):
    a, b = pair("um\ndois\n", "um\ntrês\n")
    done = run_process("texto", a, b)
    assert done.returncode == 1 and done.stderr == b""
    assert done.stdout.decode("utf-8") == logic.unified("um\ndois\n", "um\ntrês\n", str(a), str(b))
    assert "+três\n" in done.stdout.decode("utf-8")
    done = run_process("texto", a, a)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    done = run_process("texto", a, tmp_path / "sumiu.txt")
    message = done.stderr.decode("utf-8")
    assert done.returncode == 2 and done.stdout == b""
    assert message.startswith("Erro: ") and "Traceback" not in message


def test_text_options(pair, capsysbinary):
    a, b = pair("Um  dois\n", "um dois\n")
    assert run("texto", a, b, "--ignorar-espacos") == 1
    assert run("texto", a, b, "--ignorar-maiusculas") == 1
    capsysbinary.readouterr()
    assert run("texto", a, b, "--ignorar-espacos", "--ignorar-maiusculas") == 0
    assert capsysbinary.readouterr().out == b""


def test_line_endings_are_a_difference(pair, capsys):
    a, b = pair("Um\r\ndois\r\n", "Um\ndois\n")
    assert run("texto", a, b) == 1
    out, err = capsys.readouterr()
    assert "-Um\n" in out and "quebras de linha" in err
    assert run("texto", a, b, "--ignorar-espacos") == 0
    a, b = pair("UM\r\n", "um\n")
    assert run("texto", a, b, "--ignorar-maiusculas") == 1


def test_standard_input_keeps_line_endings(pair):
    a, _ = pair("um\r\ndois\r\n", "")
    assert run_process("texto", a, "-", data=a.read_bytes()).returncode == 0
    assert run_process("texto", "-", a, data=b"um\ndois\n").returncode == 1


@pytest.mark.parametrize("content,message", [(b"\x00\x01", "binário"), (b"x\n" * 9, "linhas")])
def test_text_limits(pair, capsys, monkeypatch, content, message):
    monkeypatch.setattr(logic, "MAX_LINES", 5)
    assert run("texto", *pair(content, "x")) == 2
    assert message in capsys.readouterr().err


def test_big_file_is_refused(pair, capsys, monkeypatch):
    monkeypatch.setattr(logic, "MAX_TEXT_BYTES", 5)
    assert run("texto", *pair("123456", "x")) == 2
    assert "grande demais" in capsys.readouterr().err


# -- JSON -------------------------------------------------------------------
def test_json_report(pair, capsys):
    a, b = pair('{"a": 1, "l": [1, 2]}', '\ufeff{"l": [2, 1], "a": "ação"}')
    assert run("json", a, b, "--ignorar-ordem") == 1
    assert json.loads(capsys.readouterr().out) == [
        {"caminho": "$.a", "tipo": "alterado", "antes": 1, "depois": "ação"}
    ]
    assert run("json", a, b) == 1
    assert len(json.loads(capsys.readouterr().out)) == 3


def test_equivalent_json_gives_an_empty_report(pair, capsys):
    assert run("json", *pair('{"a": 1, "b": 2}', '{"b": 2.0, "a": 1}')) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_invalid_json_shows_the_position(pair, tmp_path, capsys):
    target = tmp_path / "r.json"
    assert run("json", *pair("{}", '{\n  "a" 1}'), "--saida", target) == 2
    message = capsys.readouterr().err
    assert "JSON B inválido: linha 2, coluna 7" in message and not target.exists()


@pytest.mark.parametrize("depth", [500, 5_000, 100_000])
def test_deep_json_never_breaks(pair, depth):
    done = run_process("json", *pair("0", "[" * depth + "]" * depth))
    assert done.returncode in (1, 2) and b"Traceback" not in done.stderr
    assert done.stdout if done.returncode == 1 else "aninhado" in done.stderr.decode("utf-8")


# -- imagens ----------------------------------------------------------------
def test_images(tmp_path, capsysbinary):
    a = _image(tmp_path / "a.png")
    b = _image(tmp_path / "b.png", dot=((3, 4), (250, 0, 0, 255)))
    target = tmp_path / "diferenca.png"
    assert run("imagem", a, b, "--saida", target) == 1
    assert target.read_bytes() == logic.image_diff(a, b).diff_png
    out, err = capsysbinary.readouterr()
    assert out == b"" and b"1 pixel(s)" in err
    assert run("imagem", a, b, "--tolerancia", 5) == 0
    assert capsysbinary.readouterr().out == logic.image_diff(a, b, tolerance=5).diff_png


def test_images_of_different_sizes(tmp_path, capsysbinary):
    a, b = _image(tmp_path / "a.png"), _image(tmp_path / "b.png", (10, 9))
    assert run("imagem", a, b) == 1
    assert "10x8 e 10x9" in capsysbinary.readouterr().err.decode()


def test_image_from_standard_input(tmp_path):
    a = _image(tmp_path / "a.png")
    done = run_process("imagem", "-", a, data=a.read_bytes())
    assert done.returncode == 0 and done.stdout.startswith(b"\x89PNG\r\n\x1a\n")


def test_image_errors(tmp_path, capsys, monkeypatch):
    good, bad = _image(tmp_path / "a.png"), tmp_path / "ruim.png"
    bad.write_text("nada")
    assert run("imagem", good, bad) == 2
    assert "imagem B" in capsys.readouterr().err
    assert run("imagem", good, good, "--tolerancia", 999) == 2
    monkeypatch.setattr(logic, "MAX_PIXELS", 10)
    assert run("imagem", good, good) == 2
    assert "grande demais" in capsys.readouterr().err


def test_png_is_refused_on_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    image = _image(tmp_path / "a.png")
    with pytest.raises(SystemExit) as stop:
        run("imagem", image, image)
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and "--saida" in err


# -- comum ------------------------------------------------------------------
def test_existing_file_needs_permission(pair, tmp_path, capsys):
    a, b = pair("um\n", "dois\n")
    target = tmp_path / "saida.diff"
    target.write_text("meu")
    assert run("texto", a, b, "--saida", target) == 2
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert run("texto", a, b, "--saida", target, "--substituir") == 1
    assert target.read_bytes() == logic.unified("um\n", "dois\n", str(a), str(b)).encode()


@pytest.mark.parametrize("args", [[], ["texto", "a"], ["texto", "-", "-"], ["pdf", "a", "b"]])
def test_wrong_usage(args):
    with pytest.raises(SystemExit) as stop:
        run(*args)
    assert stop.value.code == 2


@pytest.mark.parametrize("args", [["--help"], ["texto", "--help"]])
def test_help_explains_the_exit_codes(capsys, args):
    with pytest.raises(SystemExit) as stop:
        run(*args)
    text = " ".join(capsys.readouterr().out.split())
    assert stop.value.code == 0 and "1 se diferentes e 2 em caso de erro" in text


# -- explicar com IA ----------------------------------------------------------
PASSWORD = "Tr0c" + "ad0-9x"


class FakeAI:
    def __init__(self, finish="stop", **answer):
        self.finish = finish
        self.requests = []
        self.answer = {
            "resumo": "Mudou.",
            "pontos": [{"arquivo": "B", "trecho": "sumiu", "explicacao": "Inventado."}],
            "commit": {"titulo": "Troca o número", "corpo": "Motivo."},
        } | answer

    async def chat(self, messages, **options):
        self.requests.append(messages)
        return ChatResult(json.dumps(self.answer), "modelo", self.finish, Usage(10, 5, 15))


def explain_run(client, *args):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main(["explicar", *map(str, args), "--sim"], client=client)


def test_explain_writes_the_report(pair, capsys):
    client = FakeAI()
    assert explain_run(client, *pair("um\n", f'senha = "{PASSWORD}"\n'), "--uso") == 0
    out, err = capsys.readouterr()
    assert "RESUMO\nMudou." in out and out.endswith("Troca o número\n\nMotivo.\n")
    assert "- [não conferido] sumiu em B" in out
    assert "conter segredo" in err and "não foram encontrados" in err and "total 15" in err
    sent = "".join(message["content"] for message in client.requests[0])
    assert PASSWORD not in sent + out + err and "a.txt" not in sent


def test_only_the_commit_message(pair, tmp_path, capsys):
    paths = pair("um\n", "dois\n")
    before = [path.read_bytes() for path in paths]
    assert explain_run(FakeAI(), *paths, "--so-commit") == 0
    assert capsys.readouterr().out == "Troca o número\n\nMotivo.\n"
    assert [path.read_bytes() for path in paths] == before
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.txt", "b.txt"]
    assert explain_run(FakeAI(commit=None), *paths, "--so-commit") == 1
    assert capsys.readouterr().out == ""


def test_preview_is_what_is_sent_and_needs_no_key(pair, capsys, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(explain.Isolation, "__init__", lambda self: setattr(self, "nonce", "abc1"))
    paths = pair("um\n", "dois\n")
    client = FakeAI()
    assert explain_run(client, *paths, "--ver-envio") == 0
    out, err = capsys.readouterr()
    assert client.requests == [] and "nada foi enviado" in err
    assert explain_run(client, *paths) == 0
    ((system, user),) = client.requests
    assert user["content"] == out and system["content"] in err
    capsys.readouterr()
    assert explain_run(None, *paths) == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


def test_explain_failures(pair, tmp_path, capsys):
    client = FakeAI(finish="length")
    different = pair("um\n", "dois\n")
    target = tmp_path / "saida.txt"
    assert explain_run(client, *different, "--saida", target) == 1
    assert "cortada" in capsys.readouterr().err and not target.exists()
    client = FakeAI()
    target.write_text("meu")
    assert explain_run(client, *different, "--saida", target) == 1
    assert explain_run(client, *pair("um\n", "um\n")) == 1
    assert "Não há diferença" in capsys.readouterr().err
    assert explain_run(client, *pair("um\n", "x" * 60_001)) == 1
    assert client.requests == [] and target.read_text() == "meu"


@pytest.mark.parametrize("mode", ["texto", "json", "imagem"])
@pytest.mark.parametrize("option", ["--modelo=x", "--ver-envio", "--so-commit"])
def test_comparing_has_no_ai_option(mode, option):
    with pytest.raises(SystemExit) as stop:
        run(mode, "a", "b", option)
    assert stop.value.code == 2


def test_comparing_never_calls_the_ai(pair):
    client = FakeAI()
    assert cli.main(["texto", *map(str, pair("um\n", "dois\n"))], client=client) == 1
    assert cli.main(["json", *map(str, pair("1", "1"))], client=client) == 0
    assert client.requests == []


def test_ctrl_c_writes_what_was_paid_as_incomplete(pair, tmp_path, monkeypatch, capsys):
    class Stops(FakeAI):
        async def chat(self, messages, **options):
            if self.requests:
                raise KeyboardInterrupt
            return await super().chat(messages, **options)

    paths = pair("um\n", "linha nova\n" * 4000)
    target = tmp_path / "saida.txt"
    assert explain_run(Stops(), *paths, "--saida", target) == 1
    assert target.read_text("utf-8").startswith("EXPLICAÇÃO INCOMPLETA. Ficou de fora:")
    assert "Cancelado" in capsys.readouterr().err
    assert explain_run(Stops(), *paths, "--so-commit") == 1
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(pair, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    client = FakeAI()
    paths = map(str, pair("um\n", f'senha = "{PASSWORD}"\n'))
    assert cli.main(["explicar", *paths], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.requests) == sent and bool(out) == sent and PASSWORD not in err
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if typed:  # o aviso de segredo vem antes da pergunta
        assert "conter segredo" in err.partition("[s/N]")[0]
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.requests[0])
