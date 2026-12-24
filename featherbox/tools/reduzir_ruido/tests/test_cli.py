"""Linha de comando com sons curtos; sem ffmpeg, só os erros de uso são testados."""

import tempfile
import wave

import pytest

from .. import cli, logic, model
from .test_media import TOOLS, click, digest, ffmpeg, sound

needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")
NOISE = "aevalsrc='(random(0)-0.5)/50+if(between(t,1,1.5),sin(880*PI*t)/2,0)':s=44100:d=2"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Nem a pasta de modelos do usuário nem a rede são usadas; nada fica na área temporária."""
    work = tmp_path / "temporaria"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    monkeypatch.setattr(logic, "default_models_dir", lambda: tmp_path / "modelos")
    monkeypatch.setattr(model, "download", lambda *_args: pytest.fail("baixou sem pedir"))
    yield
    assert not list(work.iterdir()) and not list(tmp_path.glob(".parcial-*"))


@pytest.mark.parametrize(
    "arguments, reason",
    [
        ([], "--baixar-modelo"),
        (["a.wav"], "--saida"),
        (["a.wav", "--saida", "b.wav", "--intensidade", "101"], "0 a 100"),
        (["a.wav", "--saida", "b.wav", "--intensidade", "nan"], "0 a 100"),
        (["a.wav", "--saida", "b.wav", "--faixa", "0"], "a partir de 1"),
        (["a.wav", "--saida", "b.wav", "--metodo", "outro"], "--metodo"),
        (["a.wav", "--saida", "b.wav", "--trecho", "abc"], "Tempo inválido"),
    ],
)
def test_wrong_use(capsys, arguments, reason):
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2 and reason in capsys.readouterr().err


def test_help_tells_the_limits(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert logic.QUALITY_WARNING in text and "(padrão: 75)" in text
    assert "só para chiado leve e constante em fala clara" in text


@needs_ffmpeg
def test_fast_method(tmp_path, capsys):
    file = sound(tmp_path / "a.wav", source=NOISE)
    before, output = digest(file), tmp_path / "b.wav"
    arguments = [str(file), "--metodo", "rapido", "--saida", str(output)]
    assert cli.main(arguments) == 0
    text = capsys.readouterr().err
    assert logic.QUALITY_WARNING in text and "--trecho" in text and "Salvo em" in text
    assert text.index(logic.QUALITY_WARNING) < text.index("Reduzindo o ruído")
    with wave.open(str(output)) as saved:
        assert saved.getparams()[:3] == (1, 3, 44_100)  # um canal, 24 bits e a mesma taxa
        assert abs(saved.getnframes() - 88_200) <= 44
    first = digest(output)
    assert cli.main(arguments) == 1
    assert "--substituir" in capsys.readouterr().err and digest(output) == first
    assert cli.main([*arguments, "--intensidade", "0", "--substituir"]) == 0
    assert digest(output) != first and digest(file) == before


@needs_ffmpeg
def test_excerpt_to_listen(tmp_path):
    file = tmp_path / "a.mkv"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=4", "-f", "lavfi", "-i", click()),
        *("-c:v", "ffv1", "-c:a", "pcm_s16le", file),
    )
    output = tmp_path / "ouvir.wav"
    arguments = [str(file), "--metodo", "rapido", "--trecho", "1,5", "--saida", str(output)]
    assert cli.main(arguments) == 0
    with wave.open(str(output)) as saved:
        assert saved.getnframes() == 48_000 * 2.5


@needs_ffmpeg
def test_refusals_come_before_the_work(tmp_path, monkeypatch, capsys):
    file = sound(tmp_path / "a.wav", source=NOISE)
    before = digest(file)
    monkeypatch.setattr(logic, "clean", lambda *_args, **_options: pytest.fail("tratou"))

    def refusal(*arguments) -> str:
        assert cli.main([str(file), *map(str, arguments)]) == 1
        return capsys.readouterr().err

    fast = ("--metodo", "rapido", "--saida")
    text = refusal("--saida", tmp_path / "b.wav")  # sem o modelo
    assert all(part in text for part in ("10 MB", "Apache-2.0", "huggingface.co/Ceva-IP"))
    assert "--baixar-modelo" in text
    assert "nunca é alterado" in refusal(*fast, file, "--substituir")
    assert "terminado em .wav" in refusal(*fast, tmp_path / "b.mp4")
    assert "faixa de som 2" in refusal(*fast, tmp_path / "b.wav", "--faixa", "2")
    assert "depois do final" in refusal(*fast, tmp_path / "b.wav", "--trecho", "9")
    assert not (tmp_path / "b.wav").exists() and digest(file) == before


def test_only_downloads(tmp_path, monkeypatch, capsys):
    def download(folder, progress, _cancel):
        progress.stage = "Baixando"
        found.append(folder)

    found = []
    monkeypatch.setattr(model, "download", download)
    assert cli.main(["--baixar-modelo", "--modelos", str(tmp_path / "m")]) == 0
    text = capsys.readouterr().err
    assert found == [tmp_path / "m"] and "Apache-2.0" in text and "verificado" in text
