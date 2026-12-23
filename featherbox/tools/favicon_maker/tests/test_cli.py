import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from .. import cli, logic
from .test_logic import _files, _logo

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run_process(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        input=data,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )


def unzip(data):
    # O ZIP guarda a hora de criação: a comparação é pelo conteúdo de cada arquivo.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_default_set_matches_the_logic(tmp_path, capsysbinary):
    source, target = _logo(tmp_path / "logo.png"), tmp_path / "icones.zip"
    assert cli.main([str(source), "--saida", str(target)]) == 0
    assert unzip(target.read_bytes()) == _files(logic.generate(source))
    out, err = capsysbinary.readouterr()
    assert out == b"" and str(target) in err.decode() and "Aviso" not in err.decode()


def test_options_reach_the_logic(tmp_path):
    source, target = _logo(tmp_path / "logo.png", (700, 600)), tmp_path / "icones.zip"
    args = "--enquadramento recortar --margem 10 --fundo #112233 --fundo-opaco #445566".split()
    args += ["--tema", "#778899", "--nome", "Loja Ação", "--saida", str(target)]
    assert cli.main([str(source), *args]) == 0
    expected = logic.Options("crop", 10, "#112233", "#445566", "Loja Ação", "#778899")
    files = unzip(target.read_bytes())
    assert files == _files(logic.generate(source, expected))
    assert json.loads(files["site.webmanifest"])["name"] == "Loja Ação"


@pytest.mark.parametrize("extension", ["jpg", "webp"])
def test_other_image_types(tmp_path, extension):
    source, target = tmp_path / f"logo.{extension}", tmp_path / "icones.zip"
    Image.new("RGB", (512, 512), (200, 0, 0)).save(source)
    assert cli.main([str(source), "--saida", str(target)]) == 0
    assert "favicon.ico" in unzip(target.read_bytes())


def test_warnings_go_to_stderr_and_the_zip_stays_intact(tmp_path):
    source = _logo(tmp_path / "logo.png", (100, 50))
    done = run_process("-", data=source.read_bytes())
    assert done.returncode == 0, done.stderr
    assert unzip(done.stdout) == _files(logic.generate(source))
    assert done.stderr.decode("utf-8").count("Aviso: ") == 2


def test_svg_is_refused_with_the_reason(tmp_path, capsys):
    source, target = tmp_path / "logo.SVG", tmp_path / "icones.zip"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>')
    assert cli.main([str(source), "--saida", str(target)]) == 1
    message = capsys.readouterr().err
    assert "SVG" in message and "tela" in message and "PNG" in message
    assert not target.exists()


def test_zip_is_refused_on_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as stop:
        cli.main([str(_logo(tmp_path / "logo.png"))])
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and "--saida" in err


@pytest.mark.parametrize("args", [["--margem", "90"], ["--tema", '"><script>']])
def test_invalid_options_create_nothing(tmp_path, capsys, args):
    target = tmp_path / "icones.zip"
    assert cli.main([str(_logo(tmp_path / "a.png")), *args, "--saida", str(target)]) == 1
    assert capsys.readouterr().err.startswith("Erro: ") and not target.exists()


def test_broken_image(tmp_path):
    bad = tmp_path / "ruim.png"
    bad.write_text("nada")
    done = run_process(bad)
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "abrir a imagem" in message and "Traceback" not in message


def test_huge_image_is_refused(tmp_path, monkeypatch, capsysbinary):
    monkeypatch.setattr(logic, "MAX_PIXELS", 1000)
    assert cli.main([str(_logo(tmp_path / "a.png"))]) == 1
    out, err = capsysbinary.readouterr()
    assert out == b"" and "grande demais" in err.decode()


def test_existing_file_needs_permission(tmp_path, capsys):
    source, target = _logo(tmp_path / "logo.png"), tmp_path / "icones.zip"
    target.write_text("meu")
    assert cli.main([str(source), "--saida", str(target)]) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert cli.main([str(source), "--saida", str(target), "--substituir"]) == 0
    assert zipfile.is_zipfile(target)
