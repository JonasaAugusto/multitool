"""Legenda gravada com a placa de vídeo: opção desligada, argumentos, volta ao processador.

Nenhum caso depende de haver placa: ela "falha" de propósito, e o único que codifica nela de
verdade se pula quando ela não passa no teste.
"""

import inspect
import threading
from pathlib import Path

import pytest

from featherbox_kit import h264, media
from featherbox_kit.files import saving_to

from .. import cli, logic
from .test_media import SRT, TOOLS, at, digest, letters, make

pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")

NVIDIA = h264.Hardware("h264_nvenc", "NVIDIA")
FILTER = "-vf scale=trunc(iw/2)*2:trunc(ih/2)*2,subtitles=filename=legenda.ass:fontsdir=fontes"
# O trecho de vídeo de antes da opção existir, por qualidade: não pode mudar.
BEFORE = {
    "alta": "-c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p",
    "media": "-c:v libx264 -preset medium -crf 21 -pix_fmt yuv420p",
    "baixa": "-c:v libx264 -preset medium -crf 25 -pix_fmt yuv420p",
}


@pytest.fixture(autouse=True)
def forgotten():
    h264.forget()
    yield
    h264.forget()


@pytest.fixture(scope="module")
def video(tmp_path_factory) -> Path:
    return make(tmp_path_factory.mktemp("placa") / "a.mp4")


@pytest.fixture
def burn(tmp_path, video):
    folder, text = tmp_path / "trabalho", tmp_path / "a.srt"
    folder.mkdir()
    text.write_text(SRT, "utf-8")
    before = digest(video)

    def run(name="s.mp4", **options) -> tuple[Path, logic.Result]:
        output = tmp_path / "saida" / name
        output.parent.mkdir(exist_ok=True)
        options.setdefault("quality", "baixa")
        with saving_to(output) as partial:
            result = logic.burn(
                video, logic.read_subtitle(text), logic.Style(), partial, folder, **options
            )
        return output, result

    yield run
    assert digest(video) == before and not list(folder.iterdir())  # nada de trabalho fica


def card(monkeypatch, hardware: h264.Hardware):
    monkeypatch.setattr(h264, "detect", lambda ffmpeg, cancel=None: hardware)


def recording(monkeypatch, on_card=None):
    """Executa o ffmpeg de verdade, menos nas chamadas com a placa. Devolve os argumentos vistos."""
    real, calls = media.run, []

    def run(tools, arguments, **options):
        if "-c:v" in arguments and "png" not in arguments:
            calls.append(" ".join(arguments[:-1]))
        if "h264_nvenc" in arguments and on_card:
            Path(arguments[-1]).write_bytes(b"pela metade")
            return on_card()
        return real(tools, arguments, **options)

    monkeypatch.setattr(media, "run", run)
    return calls


def broken():
    raise media.MediaError("O ffmpeg não conseguiu processar o arquivo.")


def test_off_by_default():
    assert inspect.signature(logic.burn).parameters["gpu"].default is False
    assert cli._parser().parse_args(["a.mp4", "a.srt", "--saida", "b.mp4"]).placa_de_video is False


@pytest.mark.parametrize("quality", list(BEFORE))
def test_without_the_option_the_arguments_are_the_old_ones(burn, monkeypatch, quality):
    monkeypatch.setattr(h264, "detect", lambda *a, **k: 1 / 0)  # a placa nem é testada
    calls = recording(monkeypatch)
    _, result = burn(quality=quality)
    expected = f"-map 0:V:0 -map 0:1 -c:a:0 copy {FILTER} {BEFORE[quality]} -movflags +faststart"
    assert calls == [calls[0]] and calls[0].endswith(f"{expected} -f mp4")
    assert result.notes == ()


@pytest.mark.parametrize("quality, crf", [("alta", 18), ("media", 21), ("baixa", 25)])
def test_failure_on_the_card_redoes_the_video_and_warns(burn, monkeypatch, quality, crf):
    card(monkeypatch, NVIDIA)
    calls = recording(monkeypatch, on_card=broken)
    status = logic.Status()
    output, result = burn(quality=quality, gpu=True, status=status)
    on_card = " ".join(h264.hardware_arguments("h264_nvenc", crf))
    old = f"-c:v libx264 -preset medium -crf {crf}"
    assert len(calls) == 2 and calls[1].endswith(f"{BEFORE[quality]} -movflags +faststart -f mp4")
    assert calls[0] == calls[1].replace(old, on_card)  # só o codificador de vídeo muda
    assert "-protocol_whitelist file -format_whitelist" in calls[0]
    assert result.notes == (h264.FELL_BACK,) and status.stage == "Refazendo no processador"
    assert status.fraction == 1 and abs(result.duration - 3) < 0.1
    info = media.probe(TOOLS, output)  # inteiro e com a legenda: nada do que a placa deixou
    assert [s.codec for s in info.streams] == ["h264", "aac"] and info.video.pix_fmt == "yuv420p"
    assert letters(at(output, 1.5))[2] > 0.8 and letters(at(output, 0.5)) is None
    assert [p.name for p in output.parent.iterdir()] == ["s.mp4"]


def test_output_of_the_card_without_image_is_redone(burn, monkeypatch):
    card(monkeypatch, NVIDIA)
    calls = recording(monkeypatch, on_card=lambda: "")  # "terminou bem", mas o arquivo não presta
    output, result = burn(gpu=True)
    assert result.notes == (h264.FELL_BACK,) and len(calls) == 2
    assert media.probe(TOOLS, output).video.codec == "h264"


def test_card_asked_but_unavailable_warns(burn, monkeypatch):
    card(monkeypatch, h264.Hardware())
    calls = recording(monkeypatch)
    _, result = burn(gpu=True)
    assert result.notes == (h264.NOT_USED,) and len(calls) == 1 and "libx264" in calls[0]


def test_failure_on_both_is_the_usual_error_and_nothing_is_left(burn, monkeypatch, tmp_path):
    card(monkeypatch, NVIDIA)
    real = media.run

    def run(tools, arguments, **options):
        if "-c:v" in arguments:
            broken()
        return real(tools, arguments, **options)

    monkeypatch.setattr(media, "run", run)
    with pytest.raises(logic.BurnError, match="não conseguiu processar"):
        burn(gpu=True)
    assert not list((tmp_path / "saida").iterdir())


def test_cancel_on_the_card_is_not_retried_and_leaves_nothing(burn, monkeypatch, tmp_path):
    card(monkeypatch, NVIDIA)

    def stopped():
        raise media.MediaCancelled("Operação cancelada.")

    calls = recording(monkeypatch, on_card=stopped)
    with pytest.raises(logic.Cancelled):
        burn(gpu=True)
    assert len(calls) == 1 and not list((tmp_path / "saida").iterdir())


def test_cancel_while_redoing_stops_too(burn, monkeypatch, tmp_path):
    card(monkeypatch, NVIDIA)
    cancel = threading.Event()

    def failing():
        cancel.set()  # a pessoa cancela bem quando a placa falha
        broken()

    calls = recording(monkeypatch, on_card=failing)
    with pytest.raises(logic.Cancelled):
        burn(gpu=True, cancel=cancel)
    assert len(calls) == 2 and not list((tmp_path / "saida").iterdir())


def test_cli_warns_when_the_card_is_not_there(video, tmp_path, monkeypatch, capsys):
    card(monkeypatch, h264.Hardware())
    text, output = tmp_path / "a.srt", tmp_path / "b.mp4"
    text.write_text(SRT, "utf-8")
    arguments = [str(video), str(text), "--qualidade", "baixa", "--placa-de-video"]
    assert cli.main([*arguments, "--saida", str(output)]) == 0
    assert f"Aviso: {h264.NOT_USED}" in capsys.readouterr().err
    assert letters(at(output, 1.5))[2] > 0.8


def test_help_explains_the_cost(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--placa-de-video" in text and "arquivo costuma sair maior" in text
    assert "padrão: processador" in text


@pytest.mark.parametrize("name", ["s.mp4", "s.mkv"])
def test_real_card_draws_the_same_subtitle(burn, name):
    if not h264.detect(TOOLS.ffmpeg):
        pytest.skip("nenhum codificador de placa de vídeo passou no teste real")
    output, result = burn(name, gpu=True, quality="alta")
    assert result.notes == () and abs(result.duration - 3) < 0.1
    info = media.probe(TOOLS, output)
    assert [s.codec for s in info.streams] == ["h264", "aac"] and info.video.pix_fmt == "yuv420p"
    assert letters(at(output, 1.5))[2] > 0.8 and letters(at(output, 0.5)) is None
