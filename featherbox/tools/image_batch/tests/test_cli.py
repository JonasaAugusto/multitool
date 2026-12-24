import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from .. import background, cli, logic
from .test_background import BEST, CONTENT, MODEL, reads_all
from .test_logic import _image, _load

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run(*args):
    return cli.main([str(arg) for arg in args])


def run_process(*args):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "fotos"
    (folder / "sub").mkdir(parents=True)
    _image(folder / "b.png")
    _image(folder / "a.JPG")
    _image(folder / "sub" / "c.png")
    (folder / "notas.txt").write_text("nada")
    return folder


def options_of(monkeypatch, *args):
    """As opções que o CLI entrega à lógica."""
    seen = []

    def fake(paths, options, out_dir, progress=None):
        seen.append(options)
        return logic.BatchResult(None, 0, [])

    monkeypatch.setattr(logic, "run_batch", fake)
    assert run(*args, "--saida", "nao-existe.zip") == 1
    return seen[0]


def test_one_image_matches_the_logic(tmp_path, capsysbinary):
    source, target = _image(tmp_path / "a.png"), tmp_path / "menor.png"
    assert run(source, "--largura", 100, "--saida", target) == 0
    expected = logic.process(source, logic.Options(resize="fit", width=100))[1]
    assert target.read_bytes() == expected and _load(expected).size == (100, 50)
    out, err = capsysbinary.readouterr()
    assert out == b"" and str(target) in err.decode()


def test_folder_and_files_become_a_zip(folder, tmp_path):
    target = tmp_path / "saida.zip"
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    # b.png aparece na pasta e sozinho: entra uma vez só
    assert run(folder, folder / "b.png", "--percentual", 10, "--saida", target) == 0
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["a_editado.jpg", "b_editado.png"]
        assert _load(archive.read("b_editado.png")).size == (40, 20)
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before


def test_single_image_asked_as_zip(folder, tmp_path):
    target = tmp_path / "saida.zip"
    assert run(folder / "sub", "--percentual", 50, "--saida", target) == 0
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["c_editado.png"]


def test_format_follows_the_extension_of_a_single_image(tmp_path):
    source, target = _image(tmp_path / "a.png"), tmp_path / "a.webp"
    assert run(source, "--saida", target) == 0
    assert _load(target.read_bytes()).format == "WEBP"


def test_unknown_extension_is_not_filled_with_another_format(tmp_path, capsys):
    source, target = _image(tmp_path / "a.png"), tmp_path / "b.bmp"
    assert run(source, "--percentual", 50, "--saida", target) == 1
    assert ".bmp" in capsys.readouterr().err and not target.exists()


def test_options_reach_the_logic(tmp_path, monkeypatch):
    source, logo = _image(tmp_path / "a.png"), _image(tmp_path / "logo.png")
    args = "--proporcao 16:9 --largura 300 --altura 200 --exato --posicao centro".split()
    args += "--opacidade 40 --tamanho-marca 50 --formato jpg --qualidade 70".split()
    assert options_of(monkeypatch, source, *args, "--logo", logo) == logic.Options(
        crop="aspect",
        aspect=(16, 9),
        resize="exact",
        width=300,
        height=200,
        logo=logo,
        position="center",
        opacity=40,
        size=50,
        format="jpg",
        quality=70,
    )
    args = "--bordas 1 2 3 4 --altura 90 --ampliar --marca teste --cor #112233".split()
    assert options_of(monkeypatch, source, *args) == logic.Options(
        crop="margins",
        margins=(1, 2, 3, 4),
        resize="fit",
        height=90,
        upscale=True,
        text="teste",
        color="#112233",
    )


def test_every_position_has_a_name():
    assert sorted(cli._POSITIONS.values()) == sorted(logic.POSITIONS)


@pytest.mark.parametrize("other_name", [False, True])
def test_original_is_never_overwritten(tmp_path, capsys, other_name):
    first, second = _image(tmp_path / "a.png"), _image(tmp_path / "b.png")
    before = first.read_bytes()
    target = first
    if other_name:  # outro nome para o mesmo arquivo
        target = tmp_path / "atalho.png"
        os.link(first, target)
    for entries in ([first], [first, second], [tmp_path]):
        assert run(*entries, "--percentual", 50, "--saida", target, "--substituir") == 1
        assert "originais" in capsys.readouterr().err
    assert first.read_bytes() == before


def test_original_written_in_another_way_is_never_overwritten(tmp_path, monkeypatch, capsys):
    source = _image(tmp_path / "a.png")
    before = source.read_bytes()
    monkeypatch.chdir(tmp_path)
    assert run(source, "--percentual", 50, "--saida", "./a.png", "--substituir") == 1
    assert "originais" in capsys.readouterr().err and source.read_bytes() == before


def test_logo_is_never_overwritten(tmp_path, capsys):
    source, logo = _image(tmp_path / "a.png"), _image(tmp_path / "logo.png")
    before = logo.read_bytes()
    assert run(source, "--logo", logo, "--saida", logo, "--substituir") == 1
    assert "originais" in capsys.readouterr().err and logo.read_bytes() == before


def test_bad_file_does_not_stop_the_batch(tmp_path, capsys):
    good, bad, target = _image(tmp_path / "a.png"), tmp_path / "ruim.png", tmp_path / "s.zip"
    bad.write_text("nada")
    assert run(bad, good, tmp_path / "sumiu.png", "--formato", "webp", "--saida", target) == 0
    err = capsys.readouterr().err
    assert "Aviso: ruim.png" in err and "Aviso: sumiu.png" in err
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["a_editado.webp"]


def test_nothing_generated_is_a_failure(tmp_path):
    bad, other, target = tmp_path / "x.png", tmp_path / "y.png", tmp_path / "s.zip"
    bad.write_text("nada")
    other.write_text("nada")
    for entries in ([bad], [bad, other]):
        done = run_process(*entries, "--formato", "jpg", "--saida", target)
        message = done.stderr.decode("utf-8")
        assert done.returncode == 1 and done.stdout == b"" and not target.exists()
        assert "x.png" in message and "Erro: " in message and "Traceback" not in message


def test_empty_folder_and_no_operation(tmp_path, capsys):
    (tmp_path / "vazia").mkdir()
    target = tmp_path / "s.zip"
    assert run(tmp_path / "vazia", "--formato", "jpg", "--saida", target) == 1
    assert "pelo menos uma imagem" in capsys.readouterr().err
    assert run(_image(tmp_path / "a.png"), "--saida", tmp_path / "b.png") == 1
    assert "pelo menos uma operação" in capsys.readouterr().err


def test_huge_image_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logic, "MAX_PIXELS", 1000)
    source, target = _image(tmp_path / "a.png"), tmp_path / "b.jpg"
    assert run(source, "--saida", target) == 1
    assert "grande demais" in capsys.readouterr().err and not target.exists()


def test_many_images_need_a_zip_name(tmp_path, capsys):
    first, second = _image(tmp_path / "a.png"), _image(tmp_path / "b.png")
    assert run(first, second, "--percentual", 50, "--saida", tmp_path / "c.png") == 1
    assert ".zip" in capsys.readouterr().err


def test_piped_result_is_intact(tmp_path):
    first, second = _image(tmp_path / "a.png"), _image(tmp_path / "b.png")
    done = run_process(first, "--percentual", 50)
    assert done.returncode == 0, done.stderr
    assert done.stdout == logic.process(first, logic.Options(resize="percent", percent=50))[1]
    done = run_process(first, second, "--percentual", 50)
    with zipfile.ZipFile(io.BytesIO(done.stdout)) as archive:
        assert archive.testzip() is None and len(archive.namelist()) == 2


def test_result_is_refused_on_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as stop:
        run(_image(tmp_path / "a.png"), "--percentual", 50)
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and "--saida" in err


def test_existing_file_needs_permission(tmp_path, capsys):
    source, target = _image(tmp_path / "a.png"), tmp_path / "saida.png"
    target.write_text("meu")
    assert run(source, "--percentual", 50, "--saida", target) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert run(source, "--percentual", 50, "--saida", target, "--substituir") == 0
    assert _load(target.read_bytes()).size == (200, 100)


@pytest.mark.parametrize(
    "args",
    [
        ["--proporcao", "16x9"],
        ["--proporcao", "1:1", "--bordas", 1, 1, 1, 1],
        ["--percentual", 50, "--largura", 10],
        ["--marca", "x", "--logo", "y.png"],
        ["--formato", "gif"],
    ],
)
def test_wrong_usage(tmp_path, args):
    with pytest.raises(SystemExit) as stop:
        run(tmp_path / "a.png", *args, "--saida", tmp_path / "b.png")
    assert stop.value.code == 2


# -- assunto e fundo ---------------------------------------------------------
@pytest.fixture
def fake_model(tmp_path, monkeypatch):
    """Modelo e processo de mentira; devolve o começo da linha de comando."""
    folder = tmp_path / "modelos"
    for model in (MODEL, BEST):
        (folder / model.id).mkdir(parents=True)
        (folder / model.id / model.file.name).write_bytes(CONTENT)
    monkeypatch.setattr(background, "MODELS", {"rapido": MODEL, "melhor": BEST})
    monkeypatch.setattr(background, "worker", reads_all)
    return ["--modelos", folder]


def test_background_and_subject_reach_the_logic(tmp_path, monkeypatch, fake_model):
    seen = []

    def fake_masks(images, model, folder, **_):
        seen.append(model.id)
        return {}

    def fake_batch(paths, options, out_dir, progress=None, *, masks=None):
        seen.append(options)
        return logic.BatchResult(None, 0, [])

    monkeypatch.setattr(background, "masks", fake_masks)
    monkeypatch.setattr(logic, "run_batch", fake_batch)
    args = "--recorte assunto --proporcao 4:5 --folga 12 --fundo #112233".split()
    source, target = _image(tmp_path / "a.png"), tmp_path / "s.png"
    assert run(source, *args, *fake_model, "--modelo-fundo", "melhor", "--saida", target) == 1
    assert seen == [
        "melhor",
        logic.Options(crop="subject", aspect=(4, 5), margin=12, background="#112233"),
    ]


def test_transparent_photos_become_png(tmp_path, capsys, fake_model):
    photos = [_image(tmp_path / "a.jpg"), _image(tmp_path / "b.png")]
    before, target = [p.read_bytes() for p in photos], tmp_path / "s.zip"
    assert run(*photos, "--fundo", "transparente", *fake_model, "--saida", target) == 0
    err = capsys.readouterr().err
    assert err.index("sai em PNG") < err.index("Separando o assunto")  # antes de processar
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["a_editado.png", "b_editado.png"]
        image = _load(archive.read("a_editado.png"))
    assert image.getpixel((200, 10))[3] == 255 and image.getpixel((200, 190))[3] == 0
    assert [p.read_bytes() for p in photos] == before


@pytest.mark.parametrize("extra", [["--formato", "jpg"], []])
def test_transparent_jpg_is_refused_before_processing(
    tmp_path, capsys, monkeypatch, fake_model, extra
):
    monkeypatch.setattr(background, "masks", lambda *a, **k: pytest.fail("processou"))
    source, target = _image(tmp_path / "a.jpg"), tmp_path / "s.jpg"
    assert run(source, "--fundo", "transparente", *extra, *fake_model, "--saida", target) == 1
    assert "não guarda" in capsys.readouterr().err and not target.exists()


def test_image_that_fails_does_not_stop_the_others(tmp_path, capsys, fake_model):
    photos = [_image(tmp_path / "a.png"), _image(tmp_path / "ruim.png")]
    target = tmp_path / "s.zip"
    assert run(*photos, "--recorte", "assunto", *fake_model, "--saida", target) == 0
    assert "Aviso: ruim.png: ilegível" in capsys.readouterr().err
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["a_editado.png"]


def test_missing_model_is_explained_and_nothing_is_downloaded(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(background, "fetch", lambda *a: pytest.fail("baixou"))
    source, target = _image(tmp_path / "a.png"), tmp_path / "s.png"
    where = ["--modelos", tmp_path / "vazia"]
    assert run(source, "--fundo", "#ffffff", *where, "--saida", target) == 1
    err = capsys.readouterr().err
    assert "MB" in err and "Apache-2.0" in err and "--baixar-modelo" in err
    assert not target.exists() and not (tmp_path / "vazia").exists()


def test_model_is_downloaded_only_when_asked(tmp_path, capsys, monkeypatch, fake_model):
    asked = []

    def fake_fetch(folder, sources, progress, cancel):
        asked.append(folder)
        folder.mkdir(parents=True)
        (folder / MODEL.file.name).write_bytes(CONTENT)
        return folder

    monkeypatch.setattr(background, "fetch", fake_fetch)
    where, target = tmp_path / "novos", tmp_path / "s.png"
    assert run("--baixar-modelo", "--modelos", where) == 0
    assert asked == [where / "rapido"] and "licença de teste" in capsys.readouterr().err
    source = _image(tmp_path / "a.png")
    assert run(source, "--fundo", "#ffffff", "--modelos", where, "--saida", target) == 0
    assert len(asked) == 1 and target.exists()


@pytest.mark.parametrize(
    "args",
    [
        ["a.png", "--fundo", "azul"],
        ["a.png", "--recorte", "assunto", "--bordas", 1, 1, 1, 1],
        ["a.png", "--folga", 5, "--proporcao", "1:1"],
        ["a.png", "--fundo", "#ffffff", "--modelo-fundo", "outro"],
        ["--fundo", "#ffffff"],
    ],
)
def test_wrong_usage_of_subject_and_background(tmp_path, args):
    with pytest.raises(SystemExit) as stop:
        run(*args, "--saida", tmp_path / "b.png")
    assert stop.value.code == 2
