import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .. import cli, logic
from .test_logic import _sample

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


@pytest.fixture
def photo(tmp_path):
    return _sample(tmp_path / "foto.png")


def test_text_is_the_default(photo, capsysbinary):
    assert cli.main([str(photo), "--cores", "2"]) == 0
    assert capsysbinary.readouterr().out == b"#F0F0F0\n#112233\n"


@pytest.mark.parametrize("fmt", logic.FORMATS)
def test_every_format_matches_the_logic(photo, capsysbinary, fmt):
    assert cli.main([str(photo), "--cores", "3", "--formato", fmt]) == 0
    expected = logic.export(logic.extract(photo, 3).swatches, fmt)
    assert capsysbinary.readouterr().out == expected


def test_format_follows_the_extension(photo, tmp_path, capsysbinary):
    target = tmp_path / "paleta.CSS"
    assert cli.main([str(photo), "--saida", str(target)]) == 0
    assert target.read_bytes() == logic.export(logic.extract(photo).swatches, "css")
    out, err = capsysbinary.readouterr()
    assert out == b"" and str(target) in err.decode()


def test_minimum_difference_reaches_the_logic(tmp_path, capsysbinary):
    source = tmp_path / "tons.png"
    image = Image.new("RGB", (10, 10), (0, 0, 0))
    image.paste((30, 30, 30), (0, 0, 4, 10))
    image.save(source)
    assert cli.main([str(source)]) == 0
    assert capsysbinary.readouterr().out == b"#000000\n#1E1E1E\n"
    assert cli.main([str(source), "--diferenca", "150"]) == 0
    assert capsysbinary.readouterr().out == b"#000000\n"


def test_image_from_standard_input(photo):
    done = run_process("-", "--formato", "png", data=photo.read_bytes())
    assert done.returncode == 0, done.stderr
    assert done.stdout == logic.export(logic.extract(photo).swatches, "png")


def test_png_is_refused_on_a_terminal(photo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as stop:
        cli.main([str(photo), "--formato", "png"])
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and "--saida" in err


def test_broken_image_creates_nothing(tmp_path):
    bad, target = tmp_path / "ruim.png", tmp_path / "paleta.json"
    bad.write_bytes(b"\x89PNG\r\n\x1a\nlixo")
    done = run_process(bad, "--saida", target)
    assert done.returncode == 1 and done.stdout == b"" and not target.exists()
    message = done.stderr.decode("utf-8")
    assert message.startswith("Erro: ") and "abrir a imagem" in message
    assert "Traceback" not in message


@pytest.mark.parametrize("args", [["--cores", "99"], ["--diferenca", "999"]])
def test_values_out_of_range(photo, capsys, args):
    assert cli.main([str(photo), *args]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("Erro: ")


def test_huge_image_is_refused(photo, monkeypatch, capsys):
    monkeypatch.setattr(logic, "MAX_PIXELS", 1000)
    assert cli.main([str(photo)]) == 1
    assert "grande demais" in capsys.readouterr().err


def test_missing_image(tmp_path, capsys):
    assert cli.main([str(tmp_path / "nao.png")]) == 1
    assert capsys.readouterr().err.startswith("Erro: ")


def test_existing_file_needs_permission(photo, tmp_path, capsys):
    target = tmp_path / "paleta.txt"
    target.write_text("meu")
    assert cli.main([str(photo), "--saida", str(target)]) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert cli.main([str(photo), "--saida", str(target), "--substituir"]) == 0
    assert target.read_bytes().startswith(b"#F0F0F0\n")


def test_wrong_usage():
    with pytest.raises(SystemExit) as stop:
        cli.main(["-", "--formato", "gif"])
    assert stop.value.code == 2
