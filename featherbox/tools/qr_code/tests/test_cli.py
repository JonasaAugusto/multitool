import io
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli, logic

PNG = b"\x89PNG\r\n\x1a\n"
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run_process(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *args],
        input=data,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )


def type_text(monkeypatch, data: bytes):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), "cp1252"))


def test_saves_png(tmp_path, capsysbinary):
    target = tmp_path / "qr.png"
    assert cli.main(["olá", "--saida", str(target)]) == 0
    assert target.read_bytes() == logic.generate("olá")
    out, err = capsysbinary.readouterr()
    assert out == b"" and str(target) in err.decode()


def test_format_follows_the_extension(tmp_path):
    target = tmp_path / "qr.SVG"
    assert cli.main(["x", "--saida", str(target)]) == 0
    assert b"<svg" in target.read_bytes()


def test_options_reach_the_logic(capsysbinary):
    args = "--formato svg --correcao h --tamanho 3 --margem 1 --cor #112233 --fundo #eeeeee"
    assert cli.main(["x", *args.split()]) == 0
    expected = logic.generate(
        "x", fmt="svg", error="h", scale=3, border=1, dark="#112233", light="#eeeeee"
    )
    assert capsysbinary.readouterr().out == expected


def test_piped_png_is_intact():
    done = run_process("-", data="ação\r\n".encode())
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(PNG) and done.stdout == logic.generate("ação")


def test_png_is_refused_on_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as stop:
        cli.main(["x"])
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and "--saida" in err


def test_text_from_standard_input(monkeypatch, capsysbinary):
    type_text(monkeypatch, "\ufeffação\n".encode())
    assert cli.main(["-", "--formato", "svg"]) == 0
    assert capsysbinary.readouterr().out == logic.generate("ação", fmt="svg")


def test_input_that_is_not_utf8(monkeypatch, capsysbinary):
    type_text(monkeypatch, b"a\xe7\xe3o")
    assert cli.main(["-"]) == 1
    out, err = capsysbinary.readouterr()
    assert out == b"" and "UTF-8" in err.decode()


@pytest.mark.parametrize("args", [["  "], ["x", "--cor", "preto"], ["x", "--tamanho", "99"]])
def test_invalid_input_creates_nothing(tmp_path, args):
    target = tmp_path / "qr.png"
    done = run_process(*args, "--saida", str(target))
    assert done.returncode == 1 and done.stdout == b""
    message = done.stderr.decode("utf-8")
    assert message.startswith("Erro: ") and "Traceback" not in message
    assert not target.exists()


def test_existing_file_needs_permission(tmp_path, capsys):
    target = tmp_path / "qr.png"
    target.write_text("meu")
    assert cli.main(["x", "--saida", str(target)]) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert cli.main(["x", "--saida", str(target), "--substituir"]) == 0
    assert target.read_bytes().startswith(PNG)


def test_missing_folder(tmp_path, capsys):
    assert cli.main(["x", "--saida", str(tmp_path / "nao" / "qr.png")]) == 1
    assert "Erro: " in capsys.readouterr().err


def test_wrong_usage():
    with pytest.raises(SystemExit) as stop:
        cli.main(["x", "--formato", "gif"])
    assert stop.value.code == 2
