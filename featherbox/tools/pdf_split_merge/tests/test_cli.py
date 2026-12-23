import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader

from .. import cli, logic
from .test_logic import _pdf, _widths

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
SECRET = "segredo-123"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv(cli.PASSWORD_VARIABLE, raising=False)


@pytest.fixture
def document(tmp_path):
    return _pdf(tmp_path / "doc.pdf", [101, 102, 103, 104, 105])


def run(*args):
    return cli.main([str(arg) for arg in args])


def contents(path):
    """Nome e larguras das páginas de cada PDF do ZIP."""
    with zipfile.ZipFile(path) as archive:
        return {name: _widths(archive.read(name)) for name in archive.namelist()}


def answer(monkeypatch, *passwords):
    """Um terminal de mentira; devolve as perguntas feitas."""
    asked, replies = [], iter(passwords)

    def fake(prompt):
        asked.append(prompt)
        return next(replies)

    monkeypatch.setattr(cli.getpass, "getpass", fake)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    return asked


def test_merge_in_the_given_order(document, tmp_path, capsys):
    other, target = _pdf(tmp_path / "b.pdf", [200]), tmp_path / "final.pdf"
    before = document.read_bytes()
    assert run("juntar", other, document, "--saida", target) == 0
    assert _widths(target.read_bytes()) == [200, 101, 102, 103, 104, 105]
    out, err = capsys.readouterr()
    assert out == "" and str(target) in err and "6 página(s)" in err
    assert document.read_bytes() == before


@pytest.mark.parametrize(
    "args,ranges,block",
    [
        ([], "", 1),
        (["--modo", "intervalos", "--paginas", "1-3,5"], "1-3,5", 1),
        (["--modo", "blocos"], "", 2),
        (["--modo", "blocos", "--bloco", "3"], "", 3),
    ],
)
def test_split_has_the_same_files_as_the_screen(document, tmp_path, args, ranges, block):
    target = tmp_path / "partes.zip"
    assert run("dividir", document, *args, "--saida", target) == 0
    mode = args[1] if args else "paginas"
    expected = logic.split(logic.inspect(document), mode, ranges, block)
    assert contents(target) == contents(io.BytesIO(expected.data))


def test_extract(document, tmp_path):
    target = tmp_path / "parte.pdf"
    args = ["dividir", document, "--modo", "extrair"]
    assert run(*args, "--paginas", "5, 1-2", "--saida", target) == 0
    assert _widths(target.read_bytes()) == [105, 101, 102]
    assert run(*args, "--paginas=-2,4", "--saida", target, "--substituir") == 0
    assert _widths(target.read_bytes()) == [101, 102, 104]
    packed = tmp_path / "parte.zip"  # um só PDF, pedido em ZIP
    assert run(*args, "--paginas", "2", "--saida", packed) == 0
    assert contents(packed) == {"doc-extraido.pdf": [102]}


def test_errors_write_nothing(document, tmp_path, capsys):
    bad, target = tmp_path / "ruim.pdf", tmp_path / "saida.pdf"
    bad.write_bytes(b"%PDF-1.7 lixo")
    for args, expected in (
        (["juntar", document], "dois"),
        (["juntar", document, bad], "ruim.pdf"),
        (["juntar", document, tmp_path / "sumiu.pdf"], "sumiu.pdf"),
        (["dividir", document], ".zip"),
        (["dividir", document, "--modo", "extrair", "--paginas", "9"], "fora do documento"),
        (["dividir", document, "--modo", "blocos", "--bloco", "0"], "pelo menos 1"),
    ):
        assert run(*args, "--saida", target) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
        assert not target.exists()


def test_originals_and_existing_files_are_kept(document, tmp_path, capsys):
    other = _pdf(tmp_path / "b.pdf", [200])
    before = document.read_bytes(), other.read_bytes()
    for args in (["juntar", other, document], ["dividir", document]):
        assert run(*args, "--saida", document, "--substituir") == 1
        assert "PDFs de origem" in capsys.readouterr().err
    target = tmp_path / "saida.pdf"
    target.write_text("meu")
    assert run("juntar", other, document, "--saida", target) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_text() == "meu"
    assert (document.read_bytes(), other.read_bytes()) == before


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["dividir", "a.pdf", "--modo", "extrair"],
        ["dividir", "a.pdf", "--paginas", "1"],
        ["dividir", "a.pdf", "--bloco", "2"],
        ["dividir", "a.pdf", "--modo", "outro"],
        ["dividir", "a.pdf", "--senha", "x"],
    ],
)
def test_usage_errors(args):
    with pytest.raises(SystemExit) as stop:
        run(*args)
    assert stop.value.code == 2


def test_password_from_the_environment(document, tmp_path, monkeypatch, capsys):
    locked, target = _pdf(tmp_path / "s.pdf", [300], SECRET), tmp_path / "saida.pdf"
    args = ["juntar", locked, document, "--saida", target]
    assert run(*args) == 1
    err = capsys.readouterr().err
    assert "--pedir-senha" in err and cli.PASSWORD_VARIABLE in err
    monkeypatch.setenv(cli.PASSWORD_VARIABLE, "errada-456")
    assert run(*args) == 1
    out, err = capsys.readouterr()
    assert "senha incorreta" in err and "errada-456" not in out + err and not target.exists()
    monkeypatch.setenv(cli.PASSWORD_VARIABLE, SECRET)
    assert run(*args) == 0
    out, err = capsys.readouterr()
    assert SECRET not in out + err and not PdfReader(target).is_encrypted
    assert _widths(target.read_bytes())[:2] == [300, 101]


def test_password_typed_in_the_terminal(document, tmp_path, monkeypatch, capsys):
    first = _pdf(tmp_path / "a.pdf", [300], SECRET)
    second = _pdf(tmp_path / "b.pdf", [400], "outra-789")
    asked = answer(monkeypatch, SECRET, "outra-789", "errada-456")
    target = tmp_path / "saida.pdf"
    assert run("juntar", first, document, second, "--pedir-senha", "--saida", target) == 0
    assert asked == ["Senha de a.pdf: ", "Senha de b.pdf: "]
    assert _widths(target.read_bytes()) == [300, 101, 102, 103, 104, 105, 400]
    args = ["dividir", first, "--pedir-senha", "--saida", tmp_path / "outro.pdf"]
    assert run(*args) == 1
    out, err = capsys.readouterr()
    assert "senha incorreta" in err and not (tmp_path / "outro.pdf").exists()
    assert not any(secret in out + err for secret in (SECRET, "outra-789", "errada-456"))


def test_process(tmp_path):
    def process(*args, **environ):
        return subprocess.run(
            [sys.executable, "-m", cli.__name__, *map(str, args)],
            capture_output=True,
            input=b"",
            cwd=ROOT,
            env={**os.environ, **environ},
            timeout=60,
        )

    locked = _pdf(tmp_path / "ação.pdf", [300, 301], SECRET)
    args = ["dividir", locked, "--modo", "extrair", "--paginas", "2"]
    done = process(*args, PDF_SENHA=SECRET)
    assert done.returncode == 0, done.stderr.decode()
    assert _widths(done.stdout) == [301] and SECRET.encode() not in done.stderr
    done = process(*args)
    assert done.returncode == 1 and done.stdout == b"" and b"Traceback" not in done.stderr
    assert "ação.pdf: protegido" in done.stderr.decode("utf-8")
    done = process(*args, "--pedir-senha")  # num pipe, não fica esperando
    assert done.returncode == 2 and b"PDF_SENHA" in done.stderr
