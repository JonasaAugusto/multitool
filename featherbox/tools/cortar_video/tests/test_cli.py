"""Linha de comando com um vídeo curto; sem ffmpeg, só os erros de uso são testados."""

import pytest

from .. import cli, logic
from .test_media import H264, TOOLS, digest, ffmpeg

needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    path = tmp_path_factory.mktemp("cli") / "a.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x120:r=25:d=6", "-g", "50", *H264, path)
    return path


@pytest.fixture
def video(original):
    before = digest(original)
    yield original
    assert digest(original) == before
    assert [path.name for path in original.parent.iterdir()] == ["a.mp4"]


@pytest.mark.parametrize(
    "arguments, reason",
    [
        (["--inicio", "1"], "--saida"),
        (["--inicio", "1:99", "--simular"], "Tempo inválido"),
        (["--fim", "abc", "--simular"], "--fim"),
        (["--exato", "--quadro-chave", "seguinte", "--simular"], "não se aplica"),
    ],
)
def test_wrong_use(capsys, arguments, reason):
    with pytest.raises(SystemExit) as error:
        cli.main(["a.mp4", *arguments])
    assert error.value.code == 2 and reason in capsys.readouterr().err


@needs_ffmpeg
def test_simulation_shows_the_real_start_and_writes_nothing(video, capsys):
    assert cli.main([str(video), "--inicio", "3", "--fim", "5", "--simular"]) == 0
    output = capsys.readouterr().out
    assert "Início real: 00:00:02,000" in output
    assert "Quadro-chave seguinte: 00:00:04,000" in output
    assert "continua no vídeo" in output


@needs_ffmpeg
def test_cut_tells_the_real_start_first(video, tmp_path, capsys):
    output = tmp_path / "b.mp4"
    arguments = [str(video), "--inicio", "3", "--quadro-chave", "seguinte", "--saida", str(output)]
    assert cli.main(arguments) == 0
    text = capsys.readouterr().err
    assert text.index("Início real: 00:00:04,000") < text.index("Salvo em")
    before = digest(output)
    assert cli.main(arguments) == 1
    assert "--substituir" in capsys.readouterr().err and digest(output) == before
    assert cli.main([*arguments, "--fim", "5", "--substituir"]) == 0
    assert digest(output) != before


@needs_ffmpeg
def test_the_real_start_comes_before_the_cut(video, tmp_path, capsys, monkeypatch):
    seen = []

    def refuse(*_, **__):
        seen.append(capsys.readouterr().err)
        raise logic.CutError("parou aqui")

    monkeypatch.setattr(logic, "cut", refuse)
    assert cli.main([str(video), "--inicio", "3", "--saida", str(tmp_path / "b.mp4")]) == 1
    assert "Início real: 00:00:02,000" in seen[0]
    assert not list(tmp_path.iterdir())


@needs_ffmpeg
def test_exact(video, tmp_path):
    output = tmp_path / "c.mp4"
    assert cli.main([str(video), "--inicio", "3", "--exato", "--saida", str(output)]) == 0
    assert logic.open_source(output).info.duration == pytest.approx(3, abs=0.05)


@needs_ffmpeg
def test_refusals(video, tmp_path, capsys):
    for target, more, reason in (
        (video, ["--substituir"], "nunca é alterado"),
        (tmp_path / "a.mkv", [], ".mp4"),
        (tmp_path / "a.mp4", ["--inicio", "50"], "passa do final"),
        (tmp_path / "a.mp4", ["--inicio", "3", "--fim", "2"], "antes do fim"),
    ):
        assert cli.main([str(video), *more, "--saida", str(target)]) == 1
        assert reason in capsys.readouterr().err
    assert cli.main([str(tmp_path / "x.mp4"), "--simular"]) == 1
    assert not list(tmp_path.iterdir())
