"""Corte exato na placa de vídeo: opção desligada, argumentos, volta ao processador e avisos.

Nenhum caso depende de haver placa: ela "falha" de propósito, e o único que codifica nela de
verdade se pula quando ela não passa no teste.
"""

import inspect
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from featherbox_kit import h264, media
from featherbox_kit.files import saving_to

from .. import cli, logic
from .test_media import END, H264, START, TOOLS, digest, ffmpeg, frames, opened

pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")

NVIDIA = h264.Hardware("h264_nvenc", "NVIDIA")
# O trecho de vídeo e som do corte exato de antes da opção existir: não pode mudar.
BEFORE = (
    "-c:v libx264 -crf 18 -preset medium -pix_fmt yuv420p "
    "-c:a aac -b:a 192k -movflags +faststart -f mp4"
)


@pytest.fixture(autouse=True)
def forgotten():
    h264.forget()
    yield
    h264.forget()


@pytest.fixture(scope="module")
def video(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("placa") / "a.mp4"
    picture = ["-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=9"]
    ffmpeg(*picture, "-f", "lavfi", "-i", "sine=d=9", "-g", "60", *H264, path)
    return path


def card(monkeypatch, hardware: h264.Hardware):
    monkeypatch.setattr(h264, "detect", lambda ffmpeg, cancel=None: hardware)


def recording(monkeypatch, on_card=None):
    """Executa o ffmpeg de verdade, menos nas chamadas com a placa. Devolve os argumentos vistos."""
    real, calls = media.run, []

    def run(tools, arguments, **options):
        calls.append(" ".join(arguments[:-1]))
        if "h264_nvenc" in arguments and on_card:
            Path(arguments[-1]).write_bytes(b"pela metade")
            return on_card()
        return real(tools, arguments, **options)

    monkeypatch.setattr(media, "run", run)
    return calls


def broken():
    raise media.MediaError("O ffmpeg não conseguiu processar o arquivo.")


def exact(video: Path, output: Path, **options) -> logic.Result:
    """O resultado do corte exato, só com as notas que o corte acrescentou às do plano."""
    source = opened(video)
    plan = logic.plan(source, START, END, exact=True)
    with saving_to(output) as partial:
        result = logic.cut(source, plan, partial, tools=TOOLS, **options)
    assert result.notes[: len(plan.notes)] == plan.notes
    return replace(result, notes=result.notes[len(plan.notes) :])


def test_off_by_default():
    assert inspect.signature(logic.cut).parameters["gpu"].default is False
    assert cli._parser().parse_args(["a.mp4", "--exato"]).placa_de_video is False


def test_without_the_option_the_arguments_are_the_old_ones(video, tmp_path, monkeypatch):
    monkeypatch.setattr(h264, "detect", lambda *a, **k: 1 / 0)  # a placa nem é testada
    calls = recording(monkeypatch)
    result = exact(video, tmp_path / "s.mp4")
    assert calls[0].endswith(f"-vf scale=trunc(iw/2)*2:trunc(ih/2)*2 {BEFORE}")
    assert len([c for c in calls if "-c:v" in c]) == 1 and result.notes == ()


def test_failure_on_the_card_redoes_the_cut_and_warns(video, tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    calls = recording(monkeypatch, on_card=broken)
    stages, status = [], logic.Status()
    watch = threading.Event()

    def follow():
        while not watch.wait(0.005):
            stages.append(status.stage)

    watcher = threading.Thread(target=follow)
    watcher.start()
    try:
        result = exact(video, tmp_path / "s.mp4", gpu=True, status=status)
    finally:
        watch.set()
        watcher.join()
    encodes = [c for c in calls if "-c:v" in c and "framehash" not in c]
    on_card = " ".join(h264.hardware_arguments("h264_nvenc", 18))
    assert encodes[0].endswith(BEFORE.replace("-c:v libx264 -crf 18 -preset medium", on_card))
    assert encodes[1].endswith(BEFORE) and len(encodes) == 2
    assert all("-protocol_whitelist file -format_whitelist" in c for c in encodes)
    assert result.notes == (h264.FELL_BACK,)
    assert "Refazendo no processador" in stages
    assert result.duration == pytest.approx(END - START, abs=0.05)
    assert len(frames(tmp_path / "s.mp4", hidden=True)) in (59, 60, 61)
    assert [p.name for p in tmp_path.iterdir()] == ["s.mp4"]


def test_output_of_the_card_that_fails_the_check_is_redone(video, tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    calls = recording(monkeypatch, on_card=lambda: "")  # "terminou bem", mas o arquivo não presta
    result = exact(video, tmp_path / "s.mp4", gpu=True)
    assert result.notes == (h264.FELL_BACK,) and len([c for c in calls if "-c:v" in c]) == 2
    assert media.probe(TOOLS, tmp_path / "s.mp4").video.codec == "h264"


def test_card_asked_but_unavailable_warns(video, tmp_path, monkeypatch):
    card(monkeypatch, h264.Hardware())
    calls = recording(monkeypatch)
    result = exact(video, tmp_path / "s.mp4", gpu=True)
    assert result.notes == (h264.NOT_USED,) and calls[0].endswith(BEFORE)


def test_failure_on_both_is_the_usual_error_and_nothing_is_left(video, tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    real = media.run

    def run(tools, arguments, **options):
        if "-c:v" in arguments:
            broken()
        return real(tools, arguments, **options)

    monkeypatch.setattr(media, "run", run)
    with pytest.raises(logic.CutError, match="não conseguiu processar"):
        exact(video, tmp_path / "s.mp4", gpu=True)
    assert not list(tmp_path.iterdir())


def test_cancel_on_the_card_is_not_retried_and_leaves_nothing(video, tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)

    def stopped():
        raise media.MediaCancelled("Operação cancelada.")

    calls = recording(monkeypatch, on_card=stopped)
    with pytest.raises(logic.Cancelled):
        exact(video, tmp_path / "s.mp4", gpu=True)
    assert len(calls) == 1 and not list(tmp_path.iterdir())


def test_cancel_while_redoing_stops_too(video, tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    cancel = threading.Event()

    def failing():
        cancel.set()  # a pessoa cancela bem quando a placa falha
        broken()

    calls = recording(monkeypatch, on_card=failing)
    before = digest(video)
    with pytest.raises(logic.Cancelled):
        exact(video, tmp_path / "s.mp4", gpu=True, cancel=cancel)
    assert len(calls) == 2 and not list(tmp_path.iterdir()) and digest(video) == before


def test_option_does_nothing_without_recoding(video, tmp_path, monkeypatch):
    monkeypatch.setattr(h264, "detect", lambda *a, **k: 1 / 0)
    source = opened(video)
    plan = logic.plan(source, START, END)
    with saving_to(tmp_path / "s.mp4") as partial:
        result = logic.cut(source, plan, partial, tools=TOOLS, gpu=True)
    assert h264.NOT_USED not in result.notes and h264.FELL_BACK not in result.notes


def test_cli_needs_the_exact_cut(capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["a.mp4", "--placa-de-video", "--saida", "b.mp4"])
    assert error.value.code == 2 and "só se aplica ao corte exato" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "arquivo costuma sair maior" in text and "padrão: processador" in text


def test_cli_warns_when_the_card_is_not_there(video, tmp_path, monkeypatch, capsys):
    card(monkeypatch, h264.Hardware())
    output = tmp_path / "c.mp4"
    arguments = [str(video), "--inicio", "3", "--exato", "--placa-de-video"]
    assert cli.main([*arguments, "--saida", str(output)]) == 0
    assert f"Aviso: {h264.NOT_USED}" in capsys.readouterr().err
    assert media.probe(TOOLS, output).duration == pytest.approx(6, abs=0.05)


def test_real_card_cuts_at_the_asked_instant(video, tmp_path):
    if not h264.detect(TOOLS.ffmpeg):
        pytest.skip("nenhum codificador de placa de vídeo passou no teste real")
    result = exact(video, tmp_path / "s.mp4", gpu=True)
    assert result.notes == ()
    assert result.duration == pytest.approx(END - START, abs=0.05)
    assert len(frames(tmp_path / "s.mp4", hidden=True)) in (59, 60, 61)
