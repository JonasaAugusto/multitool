"""Gravação de arquivos e peças da linha de comando do kit."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from featherbox_kit import cli
from featherbox_kit.files import FileError, same_file, saving_to

ROOT = Path(__file__).resolve().parent.parent


# -- same_file -----------------------------------------------------------------
def test_same_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    original, other = tmp_path / "a.txt", tmp_path / "b.txt"
    original.write_bytes(b"x")
    assert same_file(original, Path("a.txt")) and same_file("pasta/../a.txt", original)
    assert not same_file(original, other)
    other.write_bytes(b"x")  # mesmo conteúdo não é o mesmo arquivo
    assert not same_file(original, other)
    os.link(original, tmp_path / "atalho.txt")
    assert same_file(original, tmp_path / "atalho.txt")
    assert same_file("novo.txt", tmp_path / "novo.txt")  # nenhum dos dois existe
    assert same_file("NOVO.txt", "novo.txt") is (os.name == "nt")


# -- saving_to -----------------------------------------------------------------
def test_saving_uses_a_partial_with_the_same_extension(tmp_path):
    target = tmp_path / "foto.PNG"
    with saving_to(target) as partial:
        assert partial.parent == tmp_path and partial.suffix == ".PNG"
        assert not partial.exists() and not target.exists()
        partial.write_bytes(b"novo")
        assert not target.exists()
    assert target.read_bytes() == b"novo" and os.listdir(tmp_path) == ["foto.PNG"]


@pytest.mark.parametrize("error", [ValueError, KeyboardInterrupt])
@pytest.mark.parametrize("old", [None, b"antigo"])
def test_failure_leaves_no_partial_and_keeps_the_old_file(tmp_path, error, old):
    target = tmp_path / "a.txt"
    if old:
        target.write_bytes(old)
    with pytest.raises(error), saving_to(target, replace=True) as partial:
        partial.write_bytes(b"meta")
        raise error
    assert os.listdir(tmp_path) == (["a.txt"] if old else [])
    assert not old or target.read_bytes() == old


def test_replace_swaps_the_file(tmp_path):
    target = tmp_path / "a.txt"
    target.write_bytes(b"antigo")
    with saving_to(target, replace=True) as partial:
        partial.write_bytes(b"novo")
        assert target.read_bytes() == b"antigo"
    assert target.read_bytes() == b"novo" and os.listdir(tmp_path) == ["a.txt"]


def test_existing_file_is_refused_before_the_work(tmp_path):
    target = tmp_path / "a.txt"
    target.write_bytes(b"antigo")
    with pytest.raises(FileExistsError) as caught, saving_to(target):
        pytest.fail("não devia começar")
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"antigo" and os.listdir(tmp_path) == ["a.txt"]


def test_file_created_during_the_work_is_not_overwritten(tmp_path):
    target = tmp_path / "a.txt"
    with pytest.raises(FileExistsError) as caught, saving_to(target) as partial:
        partial.write_bytes(b"novo")
        target.write_bytes(b"de outro")
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"de outro" and os.listdir(tmp_path) == ["a.txt"]


def test_folder_is_never_replaced(tmp_path):
    with pytest.raises(FileError, match="arquivo comum"), saving_to(tmp_path, replace=True):
        pytest.fail("não devia começar")


def test_missing_folder_is_refused_before_the_work(tmp_path):
    with pytest.raises(FileNotFoundError), saving_to(tmp_path / "nao" / "a.txt"):
        pytest.fail("não devia começar")
    assert not os.listdir(tmp_path)


# -- linha de comando ----------------------------------------------------------
def output(*argv):
    parser = argparse.ArgumentParser()
    cli.add_output(parser)
    return parser.parse_args([str(arg) for arg in argv])


def type_bytes(monkeypatch, data):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), "cp1252"))


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_text_is_utf8_from_file_or_standard_input(tmp_path, monkeypatch, bom):
    data = bom + "ação\r\nfim\n".encode()
    file = tmp_path / "a.txt"
    file.write_bytes(data)
    type_bytes(monkeypatch, data)
    assert cli.read_text(str(file)) == cli.read_text("-") == "ação\nfim\n"


def test_bytes_are_intact(tmp_path, monkeypatch):
    data = b"\xef\xbb\xbf\x00\r\n\xff"
    file = tmp_path / "a.bin"
    file.write_bytes(data)
    type_bytes(monkeypatch, data)
    assert cli.read_bytes(file) == cli.read_bytes("-") == data


def test_output_goes_to_stdout_untouched(capsysbinary):
    cli.write_output(output(), "ação\n")
    cli.write_output(output(), b"\x00\r\n")
    assert capsysbinary.readouterr() == ("ação\n".encode() + b"\x00\r\n", b"")


def test_output_file(tmp_path, capsys):
    target = tmp_path / "a.txt"
    cli.write_output(output("--saida", target), "ação\n")
    assert target.read_bytes() == "ação\n".encode()
    assert capsys.readouterr() == ("", f"Salvo em {target}\n")


def test_existing_output_needs_permission(tmp_path, capsys):
    target = tmp_path / "a.txt"
    target.write_text("meu")
    refused, allowed = output("--saida", target), output("--saida", target, "--substituir")
    for action in (lambda: cli.check_output(refused), lambda: cli.write_output(refused, "x")):
        assert cli.run(action) == 1
        message = f"Erro: {target} já existe; use --substituir para trocar.\n"
        assert capsys.readouterr().err == message
    assert target.read_text() == "meu"
    cli.check_output(allowed)
    cli.write_output(allowed, "novo")
    assert target.read_text() == "novo"


def test_check_output_accepts_stdout_and_creates_nothing(tmp_path):
    cli.check_output(output())
    cli.check_output(output("--saida", tmp_path / "a.txt"))
    assert not os.listdir(tmp_path)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (LookupError("campo inválido"), "campo inválido"),
        (FileError("O arquivo não existe mais"), "não existe mais"),
        (UnicodeDecodeError("utf-8", b"\xe7", 0, 1, "invalid"), "UTF-8"),
        (FileNotFoundError(2, "No such file", "a.txt"), "não foi possível ler ou gravar"),
        (KeyboardInterrupt(), "cancelado"),
    ],
)
def test_errors_become_a_message(capsys, error, expected):
    def action():
        raise error

    assert cli.run(action, LookupError) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("Erro: ") and expected in err


def test_utf8_message_wins_over_an_expected_value_error(capsys):
    assert cli.run(lambda: b"\xe7".decode(), ValueError) == 1
    assert "UTF-8" in capsys.readouterr().err


def test_result_and_defects_pass_through():
    assert cli.run(lambda: None) == 0
    assert cli.run(lambda: 3) == 3
    with pytest.raises(ZeroDivisionError):
        cli.run(lambda: 1 // 0, ValueError)


def _python(code):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return done


def test_redirected_streams_are_utf8():
    done = _python(
        "import sys; from featherbox_kit import cli; cli.setup_streams();"
        "print('ação →'); print('não ✓', file=sys.stderr)"
    )
    assert done.stdout.decode("utf-8").strip() == "ação →"
    assert done.stderr.decode("utf-8").strip() == "não ✓"


def test_import_does_not_bring_httpx():
    _python("import sys, featherbox_kit.cli; assert 'httpx' not in sys.modules")


# -- follow --------------------------------------------------------------------
class Steps:
    """Trabalho em etapas: cada uma espera ser lida antes de passar à próxima."""

    def __init__(self, *steps):
        self.steps = steps
        self.current = ("", 0.0)
        self.seen = threading.Semaphore(0)

    def __call__(self):
        for step in self.steps:
            self.current = step
            self.seen.acquire(timeout=10)
        return "pronto"

    def state(self):
        current = self.current
        self.seen.release()
        return current


@pytest.mark.parametrize(("options", "first"), [({}, "Lendo 0%"), ({"show_zero": False}, "Lendo")])
def test_follow_shows_each_stage_or_ten_percent_once(capsys, monkeypatch, options, first):
    monkeypatch.setattr(cli, "_POLL", 0.01)
    work = Steps(("Lendo", 0.0), ("Lendo", 0.0), ("", 0.5), ("Gravando", 0.5), ("Gravando", 0.99))
    assert cli.follow(work, threading.Event(), work.state, **options) == "pronto"
    output = capsys.readouterr()
    lines = output.err.splitlines()
    assert lines[0] == first and lines[-1] == "Gravando 99%" and not output.out
    assert len(lines) == len(set(lines)) and set(lines) <= {first, "Gravando 50%", "Gravando 99%"}


def test_follow_passes_the_error_on():
    def broken():
        raise FileError("não deu")

    cancel = threading.Event()
    with pytest.raises(FileError, match="não deu"):
        cli.follow(broken, cancel, lambda: ("", 0.0))
    assert cancel.is_set()


def test_follow_cancels_and_waits_on_interruption():
    cancel, stopped = threading.Event(), threading.Event()

    def work():
        assert cancel.wait(10)
        stopped.set()

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        cli.follow(work, cancel, interrupted)
    assert stopped.is_set()


# -- o que aparece no terminal ---------------------------------------------------
@pytest.mark.parametrize("terminal", [True, False])
def test_text_cannot_command_the_terminal(monkeypatch, terminal, tmp_path):
    text = "Ana\x1b[2J\x9b1m\u202efim\tpão 👨‍👩‍👧\r\n"
    output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    monkeypatch.setattr(output, "isatty", lambda: terminal, raising=False)
    monkeypatch.setattr(sys, "stdout", output)
    cli.write_output(argparse.Namespace(saida=None, substituir=False), text)
    shown = output.buffer.getvalue().decode()
    assert shown == ("Ana\\x1b[2J\\x9b1m\\u202efim\tpão 👨‍👩‍👧\n" if terminal else text)
    target = tmp_path / "a.txt"
    cli.write_output(argparse.Namespace(saida=target, substituir=False), text)
    assert target.read_bytes().decode() == text


def test_error_cannot_command_the_terminal(capsys):
    assert cli.fail("arquivo\x1b[2J.txt") == 1
    assert capsys.readouterr().err == "Erro: arquivo\\x1b[2J.txt\n"
