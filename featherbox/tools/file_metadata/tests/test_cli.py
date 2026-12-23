import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli, logic
from .test_logic import _mp3, _pdf, _photo

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
SECRET = "segredo-123"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv(cli.PASSWORD_VARIABLE, raising=False)


def run(*args):
    return cli.main([str(arg) for arg in args])


def run_process(*args, **environ):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        capture_output=True,
        input=b"",
        cwd=ROOT,
        env={**os.environ, **environ},
        timeout=60,
    )


def answer(monkeypatch, *passwords):
    """Um terminal de mentira; devolve as perguntas feitas."""
    asked, replies = [], iter(passwords)

    def fake(prompt):
        asked.append(prompt)
        return next(replies)

    monkeypatch.setattr(cli.getpass, "getpass", fake)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    return asked


@pytest.mark.parametrize("as_json", [False, True])
def test_same_output_as_the_screen(tmp_path, capsysbinary, as_json):
    paths = [_photo(tmp_path / "foto.jpg"), _pdf(tmp_path / "a.pdf"), _mp3(tmp_path / "ação.mp3")]
    reports = [logic.extract(path) for path in paths]
    assert run(*paths, *(["--json"] if as_json else [])) == 0
    out, err = capsysbinary.readouterr()
    expected = logic.export_json(reports) if as_json else logic.as_text(reports).encode()
    assert out == expected and err == b""
    assert "ação.mp3".encode() in out and b"-10.500000, -40.250000" in out


def test_bad_files_do_not_stop_the_others(tmp_path, capsys):
    bad = tmp_path / "ruim.jpg"
    bad.write_bytes(b"x")
    target = tmp_path / "saida.json"
    missing = tmp_path / "nada.pdf"
    good = _pdf(tmp_path / "a.pdf")
    assert run(bad, missing, tmp_path, good, "--json", "--saida", target) == 0
    assert [item["arquivo"] for item in json.loads(target.read_bytes())] == ["a.pdf"]
    err = capsys.readouterr().err
    assert "Aviso: ruim.jpg:" in err and "Aviso: nada.pdf:" in err and err.count("Aviso") == 3


def test_nothing_read_writes_nothing(tmp_path, capsys):
    bad, target = tmp_path / "ruim.jpg", tmp_path / "saida.txt"
    bad.write_bytes(b"x")
    assert run(bad, "--saida", target) == 1
    out, err = capsys.readouterr()
    assert out == "" and "nenhum arquivo" in err and not target.exists()


def test_originals_and_existing_files_are_kept(tmp_path, capsys):
    photo, other = _photo(tmp_path / "foto.jpg"), tmp_path / "notas.txt"
    before = photo.read_bytes()
    assert run(photo, "--saida", photo, "--substituir") == 1
    assert "nunca são alterados" in capsys.readouterr().err and photo.read_bytes() == before
    other.write_text("meu")
    assert run(photo, "--saida", other) == 1
    assert "--substituir" in capsys.readouterr().err and other.read_text() == "meu"
    assert run(photo, "--saida", other, "--substituir") == 0
    assert "foto.jpg" in other.read_text("utf-8")


def test_password_from_the_environment(tmp_path, monkeypatch, capsys):
    paths = [_pdf(tmp_path / "s.pdf", SECRET), _pdf(tmp_path / "livre.pdf")]
    assert run(*paths) == 0  # sem senha, só o livre
    out, err = capsys.readouterr()
    assert "== livre.pdf" in out and "== s.pdf" not in out
    assert "--pedir-senha" in err and cli.PASSWORD_VARIABLE in err
    monkeypatch.setenv(cli.PASSWORD_VARIABLE, SECRET)
    assert run(*paths) == 0
    out, err = capsys.readouterr()
    assert out.count("Relatório de teste") == 2 and err == "" and SECRET not in out
    monkeypatch.setenv(cli.PASSWORD_VARIABLE, "errada-456")
    assert run(paths[0]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "Senha incorreta" in err and "errada-456" not in err


def test_password_typed_in_the_terminal(tmp_path, monkeypatch, capsys):
    paths = [_pdf(tmp_path / "s.pdf", SECRET), _pdf(tmp_path / "livre.pdf")]
    asked = answer(monkeypatch, SECRET, "errada-456")
    assert run(*paths, "--pedir-senha") == 0
    out, err = capsys.readouterr()
    assert asked == ["Senha de s.pdf: "] and out.count("Relatório de teste") == 2
    assert SECRET not in out + err
    assert run(paths[0], "--pedir-senha") == 1
    out, err = capsys.readouterr()
    assert "Senha incorreta" in err and "errada-456" not in out + err


def test_process(tmp_path):
    path = _pdf(tmp_path / "s.pdf", SECRET)
    done = run_process(path, "--json", PDF_SENHA=SECRET)
    assert done.returncode == 0, done.stderr.decode()
    assert json.loads(done.stdout)[0]["Metadados"]["Título"] == "Relatório de teste"
    assert SECRET.encode() not in done.stdout + done.stderr
    done = run_process(path, "--pedir-senha")  # num pipe, não fica esperando
    assert done.returncode == 2 and b"PDF_SENHA" in done.stderr
    for args in ([], [path, "--senha", "x"]):
        done = run_process(*args)
        assert done.returncode == 2 and b"Traceback" not in done.stderr
