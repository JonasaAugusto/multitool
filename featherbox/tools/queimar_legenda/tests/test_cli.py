"""Linha de comando com um vídeo curto; sem ffmpeg, só os erros de uso são testados."""

import tempfile

import pytest

from .. import cli, logic
from .test_media import SRT, TOOLS, at, digest, letters, make, pixels

needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Vídeo e legenda; confere que não mudaram e que a pasta de trabalho sumiu."""
    folder, temporary = tmp_path / "entrada", tmp_path / "temp"
    folder.mkdir()
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    video, subtitle = folder / "a.mp4", folder / "a.srt"
    if TOOLS:
        make(video)
    else:
        video.write_bytes(b"x")
    subtitle.write_text(SRT, encoding="cp1252")
    before = digest(video), digest(subtitle)
    yield video, subtitle
    assert (digest(video), digest(subtitle)) == before
    assert len(list(folder.iterdir())) == 2 and not list(temporary.iterdir())


@pytest.mark.parametrize(
    "arguments, reason",
    [
        ([], "--saida"),
        (["--saida", "b.mp4", "--tamanho", "1,9"], "2 a 15"),
        (["--saida", "b.mp4", "--tamanho", "16"], "2 a 15"),
        (["--saida", "b.mp4", "--tamanho", "nan"], "2 a 15"),
        (["--saida", "b.mp4", "--fonte", "a,b"], "vírgula"),
        (["--saida", "b.mp4", "--posicao", "meio"], "--posicao"),
        (["--saida", "b.png", "--previa", "1:99"], "Tempo inválido"),
    ],
)
def test_wrong_use(capsys, arguments, reason):
    with pytest.raises(SystemExit) as error:
        cli.main(["a.mp4", "a.srt", *arguments])
    assert error.value.code == 2 and reason in capsys.readouterr().err


def test_help(capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["--help"])
    assert error.value.code == 0 and "% do lado menor" in capsys.readouterr().out


def test_refused_outputs(files, tmp_path, capsys):
    video, subtitle = files
    existing = tmp_path / "existe.mp4"
    existing.write_bytes(b"antigo")
    for target, options, reason in (
        (video, ["--substituir"], "nunca são alterados"),
        (subtitle, ["--substituir"], "nunca são alterados"),
        (existing, [], "--substituir"),
        (tmp_path / "b.avi", [], ".mp4 ou .mkv"),
        (tmp_path / "b.mp4", ["--previa", "1"], ".png"),
        (tmp_path / "não há" / "b.mp4", [], "não foi possível"),
    ):
        assert cli.main([str(video), str(subtitle), "--saida", str(target), *options]) == 1
        assert reason in capsys.readouterr().err
    assert existing.read_bytes() == b"antigo"


def test_bad_subtitle(files, tmp_path, capsys):
    empty = tmp_path / "vazia.srt"
    empty.write_text("nada")
    assert cli.main([str(files[0]), str(empty), "--saida", str(tmp_path / "b.mp4")]) == 1
    assert "nenhuma fala" in capsys.readouterr().err and not (tmp_path / "b.mp4").exists()


@needs_ffmpeg
def test_burn(files, tmp_path, capsys):
    output = tmp_path / "saída.mp4"
    arguments = [*map(str, files), "--saida", str(output), "--posicao", "topo", "--tamanho", "7,5"]
    arguments += ["--fonte", "Fonte Que Não Existe", "--qualidade", "baixa"]
    assert cli.main(arguments) == 0
    shown = capsys.readouterr()
    assert shown.out == "" and "Gravando a legenda" in shown.err and "Salvo em" in shown.err
    assert "Aviso: A fonte “Fonte Que Não Existe”" in shown.err
    assert letters(at(output, 1.5))[3] < 0.25


@needs_ffmpeg
def test_preview(files, tmp_path):
    output = tmp_path / "quadro.png"
    arguments = [*map(str, files), "--previa", "00:00:01", "--saida", str(output)]
    assert cli.main(arguments) == 0
    assert output.read_bytes().startswith(b"\x89PNG") and letters(pixels(output))[2] > 0.8


@needs_ffmpeg
def test_interruption_leaves_nothing(files, tmp_path, monkeypatch, capsys):
    def interrupted(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(logic, "burn", interrupted)
    output = tmp_path / "b.mp4"
    assert cli.main([*map(str, files), "--saida", str(output)]) == 1
    assert "cancelado" in capsys.readouterr().err
    assert sorted(path.name for path in tmp_path.iterdir()) == ["entrada", "temp"]
