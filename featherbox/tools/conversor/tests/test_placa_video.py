"""Vídeo H.264 na placa de vídeo: opção desligada, argumentos, volta ao processador e avisos.

Nenhum caso depende de haver placa: a execução do ffmpeg é trocada, ou a placa "falha" de
propósito. O único que codifica nela de verdade se pula quando ela não passa no teste.
"""

import threading

import pytest

from featherbox_kit import h264, programs

from .. import cli, logic, media
from .test_logic import image
from .test_media import FFMPEG, media_file, needs_ffmpeg, streams

NVIDIA = h264.Hardware("h264_nvenc", "NVIDIA")
# Os argumentos de vídeo de antes da opção existir, por nível: não podem mudar.
BEFORE = {
    "alta": "-c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k",
    "media": "-c:v libx264 -preset medium -crf 26 -pix_fmt yuv420p -c:a aac -b:a 128k",
    "baixa": "-c:v libx264 -preset medium -crf 31 -pix_fmt yuv420p -c:a aac -b:a 96k",
}
CARD = ("-metadata:s:v", "title=placa simulada")
EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"


@pytest.fixture(autouse=True)
def forgotten():
    h264.forget()
    yield
    h264.forget()


def card(monkeypatch, hardware: h264.Hardware):
    """Troca o teste da placa por uma resposta pronta."""
    monkeypatch.setattr(h264, "detect", lambda ffmpeg, cancel=None: hardware)


def recording(monkeypatch, fails=lambda command: False, raises: Exception | None = None):
    """Executa o ffmpeg de verdade, menos os comandos de ``fails``. Devolve os comandos vistos."""
    real, commands = media.run_program, []

    def run_program(args, **options):
        commands.append(list(args))
        if fails(args):
            if raises:
                raise raises
            target = args[-1]
            with open(target, "wb") as partial:  # o que a placa deixou pela metade
                partial.write(b"pela metade")
            return programs.ProgramResult(1, b"", "[h264_nvenc @ 0] OpenEncodeSessionEx failed")
        return real(args, **options)

    monkeypatch.setattr(media, "run_program", run_program)
    return commands


def encoders(commands) -> list[str]:
    return [c[c.index("-c:v") + 1] for c in commands if "-c:v" in c]


# -- padrão e argumentos ------------------------------------------------------
def test_off_by_default():
    assert logic.Job((), "mp4").gpu is False
    assert cli._parser().parse_args(["a.mkv"]).placa_de_video is False


@pytest.mark.parametrize("target", media.H264_TARGETS)
@pytest.mark.parametrize("quality", list(BEFORE))
def test_without_the_option_the_arguments_are_exactly_the_old_ones(target, quality):
    flags = " -movflags +faststart" if target != "mkv" else ""
    expected = f"-map 0:v:0 -map 0:a? -sn -dn -vf {EVEN} {BEFORE[quality]}{flags}"
    assert " ".join(media.output_arguments(target, quality)) == expected
    assert media.output_arguments(target, quality, 0, "") == expected.split(" ")


@pytest.mark.parametrize("quality,crf", [("alta", 20), ("media", 26), ("baixa", 31)])
def test_with_the_card_only_the_video_encoder_changes(quality, crf):
    old = " ".join(media.output_arguments("mp4", quality, 1280))
    new = " ".join(media.output_arguments("mp4", quality, 1280, "h264_nvenc"))
    on_card = " ".join(h264.hardware_arguments("h264_nvenc", crf))
    assert new == old.replace(f"-c:v libx264 -preset medium -crf {crf}", on_card)
    assert "-pix_fmt yuv420p" in new and "-movflags +faststart" in new and "-c:a aac" in new


@pytest.mark.parametrize("target", ["webm", "avi", "gif", "mp3"])
def test_other_formats_ignore_the_card(target):
    assert media.output_arguments(target, "media", 0, "h264_nvenc") == media.output_arguments(
        target, "media"
    )


def test_command_keeps_the_input_limits(tmp_path):
    command = media.command("ffmpeg", tmp_path / "a.mkv", tmp_path / "s.mp4", "mp4", "alta")
    on_card = media.command(
        "ffmpeg", tmp_path / "a.mkv", tmp_path / "s.mp4", "mp4", "alta", 0, "h264_nvenc"
    )
    for args in (command, on_card):
        assert args[args.index("-i") - 4 : args.index("-i")][::2] == [
            "-protocol_whitelist",
            "-format_whitelist",
        ]
    assert "libx264" in command and "libx264" not in on_card


def test_cli_option_reaches_the_job_and_the_warning_is_shown(tmp_path, monkeypatch, capsys):
    jobs = []

    def fake(job, folder, **options):
        jobs.append(job)
        path = folder / f"s.{job.target}"
        path.write_bytes(b"1")
        return logic.Outcome(path, path.name, 2, 1, [h264.FELL_BACK] if job.gpu else [])

    monkeypatch.setattr(logic, "run", fake)
    source = image(tmp_path / "a.png")
    assert cli.main([str(source), "--para", "jpg", "--saida", str(tmp_path / "s.jpg")]) == 0
    assert h264.FELL_BACK not in capsys.readouterr().err
    arguments = [str(source), "--para", "jpg", "--placa-de-video"]
    assert cli.main([*arguments, "--saida", str(tmp_path / "t.jpg")]) == 0
    assert [job.gpu for job in jobs] == [False, True]
    assert h264.FELL_BACK in capsys.readouterr().err


def test_help_explains_the_cost(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--placa-de-video" in text and "arquivo costuma sair maior" in text
    assert "padrão: processador" in text


# -- trabalho -----------------------------------------------------------------
@needs_ffmpeg
def test_without_the_option_the_card_is_never_tested(tmp_path, monkeypatch):
    monkeypatch.setattr(h264, "detect", lambda *a, **k: 1 / 0)
    commands = recording(monkeypatch)
    source = media_file(tmp_path / "v.mkv", video=True, seconds=1)
    outcome = logic.run(logic.Job((source,), "mp4"), tmp_path / "w")
    assert encoders(commands) == ["libx264"] and outcome.notes == []


@needs_ffmpeg
def test_card_asked_but_unavailable_warns_and_uses_libx264(tmp_path, monkeypatch):
    card(monkeypatch, h264.Hardware())
    commands = recording(monkeypatch)
    source = media_file(tmp_path / "v.mkv", video=True, seconds=1)
    outcome = logic.run(logic.Job((source,), "mp4", gpu=True), tmp_path / "w")
    assert encoders(commands) == ["libx264"] and outcome.notes == [h264.NOT_USED]
    assert streams(outcome.path) == ["h264", "aac"]


@needs_ffmpeg
def test_failure_on_the_card_redoes_the_whole_file_and_warns(tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    commands = recording(monkeypatch, fails=lambda args: "h264_nvenc" in args)
    source = media_file(tmp_path / "v.mkv", video=True, seconds=1)
    status = logic.Status()
    outcome = logic.run(logic.Job((source,), "mp4", gpu=True), tmp_path / "w", status=status)
    assert encoders(commands) == ["h264_nvenc", "libx264"]
    assert outcome.notes == [h264.FELL_BACK] and status.fraction == 1.0
    assert streams(outcome.path) == ["h264", "aac"]  # inteiro: nada do que a placa deixou
    assert b"pela metade" not in outcome.path.read_bytes()[:64]


@needs_ffmpeg
def test_in_a_batch_the_warning_names_the_file(tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    # No arquivo que dá certo, o libx264 faz o papel da placa: o caso não depende de haver uma.
    monkeypatch.setattr(
        media, "hardware_arguments", lambda encoder, crf: ["-c:v", "libx264", *CARD]
    )
    recording(
        monkeypatch,
        fails=lambda args: CARD[1] in args and args[args.index("-i") + 1].endswith("b.mkv"),
    )
    first = media_file(tmp_path / "a.mkv", video=True, seconds=1)
    second = media_file(tmp_path / "b.mkv", video=True, seconds=1)
    outcome = logic.run(logic.Job((first, second), "mp4", gpu=True), tmp_path / "w")
    assert outcome.notes == [f"b.mkv: {h264.FELL_BACK}"]


@needs_ffmpeg
def test_failure_on_both_shows_the_usual_error(tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    commands = recording(monkeypatch)
    source = tmp_path / "v.mkv"
    source.write_bytes(b"isto nao e um video" * 50)
    with pytest.raises(logic.ConversionError, match="corrompido"):
        logic.run(logic.Job((source,), "mp4", gpu=True), tmp_path / "w")
    assert encoders(commands) == ["h264_nvenc", "libx264"]


def test_cancel_on_the_card_is_not_retried(tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    monkeypatch.setattr(media, "duration", lambda *a: 1.0)
    stopped = programs.ProgramCancelled("Operação cancelada.")
    commands = recording(monkeypatch, fails=lambda args: True, raises=stopped)
    source = tmp_path / "v.mkv"
    source.write_bytes(b"x")
    job = logic.Job((source,), "mp4", gpu=True)
    with pytest.raises(logic.Cancelled, match="^Conversão cancelada.$"):
        logic.run(job, tmp_path / "w", ffmpeg="C:/ffmpeg.exe")
    assert encoders(commands) == ["h264_nvenc"]


@needs_ffmpeg
def test_cancel_during_the_second_attempt_stops_it_too(tmp_path, monkeypatch):
    card(monkeypatch, NVIDIA)
    cancel = threading.Event()
    real, commands = media.run_program, []

    def run_program(args, **options):
        commands.append(list(args))
        if "h264_nvenc" in args:
            cancel.set()  # a pessoa cancela bem quando a placa falha
            return programs.ProgramResult(1, b"", "falhou")
        return real(args, **options)

    monkeypatch.setattr(media, "run_program", run_program)
    source = media_file(tmp_path / "v.mkv", video=True, seconds=1)
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job((source,), "mp4", gpu=True), tmp_path / "w", cancel=cancel)
    assert "libx264" not in encoders(commands)


def test_option_on_something_that_is_not_h264_only_warns(tmp_path, monkeypatch):
    monkeypatch.setattr(h264, "detect", lambda *a, **k: 1 / 0)
    outcome = logic.run(logic.Job((image(tmp_path / "a.png"),), "jpg", gpu=True), tmp_path / "w")
    assert len(outcome.notes) == 1 and "só é usada em vídeo" in outcome.notes[0]
    assert not logic.encodes_h264(logic.Job((tmp_path / "a.png",), "jpg"))
    assert logic.encodes_h264(logic.Job((tmp_path / "a.mkv",), "mov"))
    assert not logic.encodes_h264(logic.Job((tmp_path / "a.mkv",), "webm"))
    assert not logic.encodes_h264(logic.Job((tmp_path / "a.mp4",), "mp4"))  # cópia


def test_no_gain_on_the_card_suggests_turning_it_off():
    job = logic.Job((), "mp4", mode="compactar")
    with pytest.raises(logic.ConversionError, match="Tente uma qualidade menor ou outro formato"):
        logic._check_gain(job, 10, 20)
    with pytest.raises(logic.ConversionError, match="Tente sem a placa de vídeo"):
        logic._check_gain(job, 10, 20, True)


# -- com a placa de verdade ---------------------------------------------------
@needs_ffmpeg
@pytest.mark.parametrize("target", media.H264_TARGETS)
def test_real_card_makes_a_valid_video(tmp_path, target):
    if not h264.detect(FFMPEG):
        pytest.skip("nenhum codificador de placa de vídeo passou no teste real")
    source = media_file(tmp_path / "v.avi", video=True, seconds=1)  # 641x361: lados ímpares
    outcome = logic.run(logic.Job((source,), target, quality="alta", gpu=True), tmp_path / "w")
    assert streams(outcome.path) == ["h264", "aac"] and outcome.notes == []
