"""Linha de comando com o processo de verdade e uma rede falsa, sem modelo e sem internet."""

from __future__ import annotations

import subprocess
import sys

import pytest
from PIL import Image

from .. import cli, images, logic, model


def fake_process(queue, task):
    """Roda no processo separado: repete os pontos em vez de usar o modelo."""
    with Image.open(task["source"]) as image:
        big = image.resize([side * task["factor"] for side in image.size], Image.Resampling.NEAREST)
    queue.put(("stage", "Ampliando…"))
    queue.put(("progress", (0.5, 1.0)))
    big.save(task["destination"])
    queue.put(("done", (*big.size, (images.NOTE_METADATA,))))


def never(*_args, **_kwargs):
    pytest.fail("não deveria chegar aqui")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))  # nunca a pasta real do usuário
    monkeypatch.setattr(logic, "available_memory", lambda: 8_000_000_000)
    monkeypatch.setattr(model, "download", never)


@pytest.fixture
def models(tmp_path):
    folder = tmp_path / "modelos"
    for chosen in model.MODELS.values():
        (folder / chosen.folder).mkdir(parents=True)
        with (folder / chosen.folder / chosen.file.name).open("wb") as stream:
            stream.truncate(chosen.file.size)
    return folder


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "foto.png"
    Image.new("RGB", (30, 20), "red").save(path)
    return path


def run(*args, target=never):
    return cli.main([str(arg) for arg in args], target=target)


@pytest.mark.parametrize("options, size", [([], (60, 40)), (["--fator", "4"], (120, 80))])
def test_enlarges(tmp_path, photo, models, capsys, options, size):
    before = photo.read_bytes()
    out = tmp_path / "maior.png"
    assert run(photo, "--saida", out, "--modelos", models, *options, target=fake_process) == 0
    with Image.open(out) as image:
        assert image.size == size
    assert photo.read_bytes() == before
    shown = capsys.readouterr()
    assert shown.out == ""
    for text in (logic.WARNING, images.NOTE_METADATA, "Ampliando… 50%", f"{size[0]} x {size[1]}"):
        assert text in shown.err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["foto.png", "maior.png", "modelos"]


@pytest.mark.parametrize("quality, size", [("rapido", "5 MB"), ("maximo", "64 MB")])
def test_without_the_model(tmp_path, photo, capsys, quality, size):
    empty = tmp_path / "vazia"
    code = run(photo, "--saida", tmp_path / "x.png", "--modelos", empty, "--qualidade", quality)
    shown = capsys.readouterr().err
    assert code == 1
    for text in (size, "BSD-3-Clause", model.MODELS[quality].repository, "--baixar-modelo"):
        assert text in shown
    assert not empty.exists() and not (tmp_path / "x.png").exists()


def test_downloads_only_when_asked(tmp_path, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(model, "download", lambda folder, quality, *_: asked.append(quality))
    assert run("--baixar-modelo", "--qualidade", "maximo", "--modelos", tmp_path) == 0
    assert asked == ["maximo"]
    assert "BSD-3-Clause" in capsys.readouterr().err


def test_present_model_is_not_downloaded_again(models, capsys):
    assert run("--baixar-modelo", "--modelos", models) == 0
    assert "nada foi baixado" in capsys.readouterr().err


def test_problems_come_before_the_download(tmp_path, photo, monkeypatch, capsys):
    """``download`` e o processo falham o teste se forem chamados."""
    big = tmp_path / "grande.png"
    Image.new("1", (2600, 2600)).save(big)
    clear = tmp_path / "clara.png"
    Image.new("RGBA", (4, 4)).save(clear)
    taken = tmp_path / "existe.png"
    taken.write_bytes(b"antigo")
    text = tmp_path / "texto.png"
    text.write_text("não é imagem", "utf-8")
    cases = [
        ([big, "--fator", 4, "--saida", tmp_path / "x.png"], "Em 2x, esta imagem cabe"),
        ([photo, "--saida", photo, "--substituir"], "própria imagem"),
        ([photo, "--saida", taken], "--substituir"),
        ([photo, "--saida", tmp_path / "x.gif"], ".png, .jpg ou .webp"),
        ([clear, "--saida", tmp_path / "x.jpg"], "transparência"),
        ([text, "--saida", tmp_path / "x.png"], "Não foi possível abrir"),
        ([tmp_path / "nada.png", "--saida", tmp_path / "x.png"], "Não foi possível ler"),
    ]
    before = photo.read_bytes()
    for args, expected in cases:
        assert run(*args, "--baixar-modelo", "--modelos", tmp_path / "vazia") == 1, expected
        assert expected in capsys.readouterr().err
    monkeypatch.setattr(logic, "available_memory", lambda: 1_000_000_000)
    assert run(photo, "--saida", tmp_path / "x.png", "--baixar-modelo") == 1
    assert "memória" in capsys.readouterr().err
    assert taken.read_bytes() == b"antigo" and photo.read_bytes() == before
    assert not (tmp_path / "x.png").exists()


def test_replaces_only_when_allowed(tmp_path, photo, models):
    out = tmp_path / "maior.png"
    out.write_bytes(b"antigo")
    args = [photo, "--saida", out, "--modelos", models, "--substituir"]
    assert run(*args, target=fake_process) == 0
    with Image.open(out) as image:
        assert image.size == (60, 40)


@pytest.mark.parametrize("args", [[], ["foto.png"], ["foto.png", "--fator", "3"]])
def test_wrong_use(args):
    with pytest.raises(SystemExit) as caught:
        run(*args)
    assert caught.value.code == 2


def test_card_is_only_used_when_asked(tmp_path, photo, models, monkeypatch, capsys):
    monkeypatch.setattr(cli.cli_gpu.gpu, "locate", lambda _folder: tmp_path / "placa")
    asked = []

    def enlarge(*_args, gpu, **_options):
        asked.append(gpu)
        return logic.Result(1, 1, ())

    monkeypatch.setattr(logic, "enlarge", enlarge)
    common = (photo, "--modelos", models, "--saida")
    run(*common, tmp_path / "a.png")
    run(*common, tmp_path / "b.png", "--placa-de-video")
    assert asked == [None, tmp_path / "placa"]


def test_card_is_installed_without_an_image(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli.cli_gpu.gpu, "install", lambda folder, *_: calls.append(folder))
    assert run("--instalar-placa-de-video", "--modelos", tmp_path) == 0
    assert calls == [tmp_path] and "Microsoft" in capsys.readouterr().err


def test_help_as_a_program():
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, "--help"], capture_output=True, encoding="utf-8"
    )
    assert done.returncode == 0 and "--baixar-modelo" in done.stdout
