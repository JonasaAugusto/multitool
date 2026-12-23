import io
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .. import cli, render

SIZE = (80, 60)


def noise(seed=1):
    return Image.frombytes("RGB", SIZE, random.Random(seed).randbytes(SIZE[0] * SIZE[1] * 3))


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "print original.png"
    noise().save(path)
    return path


def annotate(*args):
    return cli.main(["anotar", *[str(arg) for arg in args]])


def pixels(path, area):
    x, y, width, height = area
    with Image.open(path) as image:
        assert image.mode == "RGB"
        piece = image.crop((x, y, x + width, y + height))
    return {color for _, color in piece.getcolors(width * height)}


def test_redaction_erases_the_area(photo, tmp_path, capsys):
    before = photo.read_bytes()
    target = tmp_path / "ação.png"
    assert annotate(photo, "--tarja", "10,5,30,20", "--saida", target) == 0
    assert pixels(target, (10, 5, 30, 20)) == {(0, 0, 0)}
    expected = noise()
    expected.paste("black", (10, 5, 40, 25))
    with Image.open(target) as image:
        assert image.tobytes() == expected.tobytes()
    assert photo.read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted([photo.name, target.name])
    assert "Salvo em" in capsys.readouterr().err


@pytest.mark.parametrize("extension", ["png", "jpg", "jpeg"])
def test_covered_data_does_not_change_the_file(extension, tmp_path):
    files = set()
    for seed in (2, 3):
        image = noise()
        image.paste(noise(seed).crop((0, 0, 30, 20)), (10, 5))
        source, target = tmp_path / f"{seed}.png", tmp_path / f"saida-{seed}.{extension}"
        image.save(source)
        assert annotate(source, "--tarja", "10,5,30,20", "--saida", target) == 0
        files.add(target.read_bytes())
    assert len(files) == 1


def test_order_of_the_options_is_the_order_of_the_drawing(photo, tmp_path):
    text, cover = ("--texto", "12,8,Olá, mundo"), ("--tarja", "0,0,80,60")
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    assert annotate(photo, *text, *cover, "--saida", first) == 0
    assert annotate(photo, *cover, *text, "--saida", second) == 0
    assert pixels(first, (0, 0, 80, 60)) == {(0, 0, 0)}
    assert len(pixels(second, (0, 0, 80, 60))) > 1


def test_all_drawings_and_style(photo, tmp_path):
    target = tmp_path / "b.png"
    options = ["--retangulo", "2,2,20,20", "--elipse", "30,2,20,20", "--seta", "5,50,60,50"]
    options += ["--texto", "40,30,a,b", "--cor", "#00ff00", "--espessura", 2]
    assert annotate(photo, *options, "--tamanho-texto", 12, "--saida", target) == 0
    assert pixels(target, (2, 2, 20, 2)) == {(0, 255, 0)}
    assert pixels(target, (40, 50, 2, 1)) == {(0, 255, 0)}


def test_crop_comes_first(photo, tmp_path):
    target = tmp_path / "b.png"
    assert annotate(photo, "--tarja", "0,0,5,5", "--cortar", "20,10,30,25", "--saida", target) == 0
    expected = noise().crop((20, 10, 50, 35))
    expected.paste("black", (0, 0, 5, 5))
    with Image.open(target) as image:
        assert image.tobytes() == expected.tobytes()


def test_without_output_the_png_goes_to_stdout(photo, capsysbinary):
    assert annotate(photo, "--tarja", "0,0,80,60") == 0
    with Image.open(io.BytesIO(capsysbinary.readouterr().out)) as image:
        assert image.format == "PNG" and image.getextrema() == ((0, 0),) * 3


def test_image_is_not_sent_to_the_terminal(photo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as error:
        annotate(photo, "--tarja", "0,0,8,6")
    assert error.value.code == 2 and "terminal" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [[], ["--substituir"]])
def test_original_is_never_overwritten(photo, extra, tmp_path, capsys):
    before = photo.read_bytes()
    link = tmp_path / "mesmo arquivo.png"
    os.link(photo, link)
    for target in (photo, link, tmp_path / "x" / ".." / photo.name.upper()):
        if target.name.isupper() and os.name != "nt":
            continue
        assert annotate(photo, "--tarja", "0,0,8,6", "--saida", target, *extra) == 1
        assert "nunca é sobrescrita" in capsys.readouterr().err
    assert photo.read_bytes() == before


def test_other_files_are_replaced_only_when_asked(photo, tmp_path, capsys):
    target = tmp_path / "b.png"
    target.write_bytes(b"antigo")
    assert annotate(photo, "--tarja", "0,0,8,6", "--saida", target) == 1
    assert target.read_bytes() == b"antigo" and "--substituir" in capsys.readouterr().err
    assert annotate(photo, "--tarja", "0,0,8,6", "--saida", target, "--substituir") == 0
    assert pixels(target, (0, 0, 8, 6)) == {(0, 0, 0)}


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--tarja", "80,0,10,10"),
        ("--tarja", "0,60,10,10"),
        ("--elipse", "200,200,10,10"),
        ("--seta", "5,5,80,5"),
        ("--texto", "5,60,oi"),
        ("--cortar", "80,60,5,5"),
    ],
)
def test_drawing_outside_the_image_is_an_error(photo, tmp_path, capsys, option, value):
    target = tmp_path / "b.png"
    assert annotate(photo, option, value, "--saida", target) == 1
    assert "fora da imagem" in capsys.readouterr().err
    assert not target.exists()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--tarja", "1,2,3"], "X,Y,L,A"),
        (["--tarja", "1,2,3,4,5"], "X,Y,L,A"),
        (["--tarja", "1,2,3,x"], "pixels inteiros"),
        (["--tarja", "1,2,3.5,4"], "pixels inteiros"),
        (["--tarja", "1,2,0,4"], "vazia"),
        (["--seta", "1,2"], "X1,Y1,X2,Y2"),
        (["--texto", "1,2"], "X,Y,TEXTO"),
        (["--texto", "a,2,oi"], "X,Y,TEXTO"),
        ([], "pelo menos uma"),
        (["--tarja", "1,2,3,4", "--saida", "b.gif"], ".png, .jpg ou .jpeg"),
    ],
)
def test_wrong_use(photo, capsys, options, message):
    with pytest.raises(SystemExit) as error:
        annotate(photo, *options)
    assert error.value.code == 2 and message in capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--seta", "1,1,1,1"], "pontos diferentes"),
        (["--seta", "1,1,9,9", "--cor", "vermelho"], "#rrggbb"),
        (["--elipse", "1,1,9,9", "--espessura", "65"], "1 a 64"),
        (["--texto", "1,1,oi", "--tamanho-texto", "7"], "8 a 400"),
        (["--texto", "1,1, "], "Escreva o texto"),
    ],
)
def test_invalid_values(photo, capsys, options, message):
    assert annotate(photo, *options) == 1
    assert message in capsys.readouterr().err


def test_invalid_or_missing_image(tmp_path, capsys):
    source = tmp_path / "a.png"
    assert annotate(source, "--tarja", "0,0,5,5", "--saida", tmp_path / "b.png") == 1
    source.write_text("não é imagem", encoding="utf-8")
    capsys.readouterr()
    assert annotate(source, "--tarja", "0,0,5,5", "--saida", tmp_path / "b.png") == 1
    assert "Não foi possível abrir a imagem" in capsys.readouterr().err
    assert not (tmp_path / "b.png").exists()


def test_big_file_is_not_read_whole(photo, monkeypatch, capsys):
    monkeypatch.setattr(render, "MAX_BYTES", 100)
    assert len(cli._read(str(photo))) == 101
    assert annotate(photo, "--tarja", "0,0,5,5") == 1
    assert "100 MB" in capsys.readouterr().err


def test_as_a_program_through_pipes(photo):
    package = cli.__name__.rpartition(".")[0]
    root = Path(__file__).parents[package.count(".") + 2]
    result = subprocess.run(
        [sys.executable, "-m", cli.__name__, "anotar", "-", "--tarja", "0,0,80,60"],
        input=photo.read_bytes(),
        capture_output=True,
        cwd=root,
        timeout=60,
    )
    assert result.returncode == 0 and result.stderr == b""
    with Image.open(io.BytesIO(result.stdout)) as image:
        assert image.getextrema() == ((0, 0),) * 3
