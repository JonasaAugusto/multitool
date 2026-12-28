"""Codificação H.264 na placa de vídeo: teste real do codificador, argumentos e volta ao libx264.

Nada aqui depende de haver placa: os casos que a usam de verdade se pulam quando ela não passa no
teste, e os demais trocam a execução do ffmpeg por uma resposta pronta.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from featherbox_kit import h264, programs
from featherbox_kit.programs import find_program

FFMPEG = find_program("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg não instalado")


@pytest.fixture(autouse=True)
def forgotten():
    h264.forget()
    yield
    h264.forget()


@pytest.fixture
def program(tmp_path):
    """Um arquivo no lugar do ffmpeg; nunca é executado, porque a execução é trocada."""
    path = tmp_path / "ffmpeg.exe"
    path.write_bytes(b"x")
    return str(path)


def answers(monkeypatch, working: tuple[str, ...] = (), error: Exception | None = None):
    """Troca a execução: só os codificadores de ``working`` codificam. Devolve os comandos."""
    commands: list[list[str]] = []

    def run_program(args, **options):
        commands.append(list(args))
        if error:
            raise error
        encoder = args[args.index("-c:v") + 1]
        return programs.ProgramResult(0 if encoder in working else 1, b"", "")

    monkeypatch.setattr(h264, "run_program", run_program)
    return commands


# -- teste do codificador -----------------------------------------------------
def test_listed_encoder_that_fails_the_real_test_is_not_offered(monkeypatch, program):
    commands = answers(monkeypatch, working=("h264_qsv",))
    found = h264.detect(program)
    assert (found.encoder, found.maker) == ("h264_qsv", "Intel") and found
    assert [c[c.index("-c:v") + 1] for c in commands] == ["h264_nvenc", "h264_qsv"]
    assert "Intel" in found.description and "maior" in found.description


def test_first_encoder_that_works_is_used(monkeypatch, program):
    commands = answers(monkeypatch, working=("h264_nvenc", "h264_amf"))
    assert h264.detect(program) == h264.Hardware("h264_nvenc", "NVIDIA")
    assert len(commands) == 1


def test_no_encoder_works(monkeypatch, program):
    commands = answers(monkeypatch)
    found = h264.detect(program)
    assert not found and found.encoder == "" and found.description == h264.NO_HARDWARE
    assert [c[c.index("-c:v") + 1] for c in commands] == list(h264.ENCODERS)


def test_the_test_encodes_generated_frames_with_the_real_arguments(monkeypatch, program):
    commands = answers(monkeypatch)
    h264.detect(program)
    for command, encoder in zip(commands, h264.ENCODERS, strict=True):
        text = " ".join(command)
        assert command[0] == program and "-nostdin" in command
        assert "-f lavfi -i testsrc2=" in text and "-frames:v 8" in text
        assert " ".join(h264.hardware_arguments(encoder, 20)) in text
        assert text.endswith("-pix_fmt yuv420p -f null -")
        assert command.count("-i") == 1  # nenhum arquivo é aberto


def test_timeout_and_unopened_program_mean_unavailable(monkeypatch, program):
    answers(monkeypatch, error=programs.ProgramError("ffmpeg.exe demorou demais e foi encerrado."))
    assert not h264.detect(program)


def test_a_test_that_hangs_is_stopped_at_the_deadline(monkeypatch, program):
    real = programs.run_program
    asked = []

    def hang(args, **options):
        asked.append(options["timeout"])
        return real([sys.executable, "-c", "import time; time.sleep(60)"], **options)

    monkeypatch.setattr(h264, "run_program", hang)
    monkeypatch.setattr(h264, "TEST_SECONDS", 0.3)
    started = time.monotonic()
    assert not h264.detect(program)
    assert asked == [0.3] * len(h264.ENCODERS) and time.monotonic() - started < 10


def test_result_is_kept_while_the_program_is_the_same(monkeypatch, program, tmp_path):
    commands = answers(monkeypatch, working=("h264_amf",))
    assert h264.detect(program) is h264.detect(program)
    assert len(commands) == 3
    (tmp_path / "ffmpeg.exe").write_bytes(b"outra")  # o programa mudou: testa de novo
    assert h264.detect(program).maker == "AMD" and len(commands) == 6
    h264.forget()
    h264.detect(program)
    assert len(commands) == 9


def test_cancelled_test_is_not_kept(monkeypatch, program):
    commands = answers(monkeypatch, error=programs.ProgramCancelled("Operação cancelada."))
    cancel = threading.Event()
    cancel.set()
    assert not h264.detect(program, cancel) and commands == []
    cancel.clear()
    commands = answers(monkeypatch, working=("h264_nvenc",))
    assert h264.detect(program, cancel).encoder == "h264_nvenc"


def test_missing_program_and_script_are_never_run(monkeypatch, tmp_path):
    commands = answers(monkeypatch, working=tuple(h264.ENCODERS))
    script = tmp_path / "ffmpeg.cmd"
    script.write_text("@echo off\r\n", "ascii")
    assert not h264.detect(str(tmp_path / "nao-existe.exe"))
    assert not h264.detect(str(script))
    assert commands == []


@needs_ffmpeg
def test_encoder_the_real_ffmpeg_does_not_have_is_not_offered(monkeypatch):
    monkeypatch.setattr(h264, "ENCODERS", {"h264_que_nao_existe": "Nenhuma"})
    monkeypatch.setattr(h264, "hardware_arguments", lambda encoder, crf: ["-c:v", encoder])
    assert not h264.detect(FFMPEG)


@needs_ffmpeg
def test_real_detection_agrees_with_a_real_encode(tmp_path):
    """Com placa, o codificador escolhido grava um vídeo de verdade; sem placa, nada é oferecido."""
    found = h264.detect(FFMPEG)
    if not found:
        pytest.skip("nenhum codificador de placa de vídeo passou no teste real")
    target = tmp_path / "placa.mp4"
    command = [FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi"]
    command += ["-i", "testsrc2=size=640x360:rate=25:duration=1"]
    command += [*h264.hardware_arguments(found.encoder, 18), "-pix_fmt", "yuv420p", str(target)]
    subprocess.run(command, check=True, timeout=60)
    assert target.stat().st_size > 1000


# -- argumentos ---------------------------------------------------------------
@pytest.mark.parametrize("crf", [18, 20, 21, 25, 26, 31])
def test_nvenc_arguments_for_every_level_the_tools_use(crf):
    arguments = h264.hardware_arguments("h264_nvenc", crf)
    quality = arguments[arguments.index("-cq") + 1]
    assert arguments == [
        *("-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", quality),
        *("-b:v", "0", "-maxrate", "400M", "-bufsize", "800M"),
    ]
    assert quality == str(h264._NVENC_CQ[crf])


def test_better_level_never_asks_for_worse_quality():
    for encoder, option in (("h264_nvenc", "-cq"), ("h264_qsv", "-global_quality")):
        asked = [
            int(arguments[arguments.index(option) + 1])
            for arguments in (h264.hardware_arguments(encoder, crf) for crf in range(10, 40))
        ]
        assert asked == sorted(asked) and all(1 <= number <= 51 for number in asked)
    assert [h264._nvenc_quality(crf) for crf in (10, 19, 23, 28, 40, 60)] == [5, 16, 27, 32, 45, 51]


def test_arguments_of_the_other_makers():
    assert h264.hardware_arguments("h264_qsv", 20) == [
        *("-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "16"),
    ]
    assert h264.hardware_arguments("h264_amf", 20) == [
        *("-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp"),
        *("-qp_i", "16", "-qp_p", "16", "-qp_b", "16"),
    ]
    with pytest.raises(ValueError, match="desconhecido"):
        h264.hardware_arguments("libx264", 20)


# -- escolha e volta ao processador -------------------------------------------
def test_not_wanted_never_tests(monkeypatch, program):
    commands = answers(monkeypatch, working=tuple(h264.ENCODERS))
    assert h264.choose(program, False) == ("", ())
    assert commands == []


def test_wanted_and_available(monkeypatch, program):
    answers(monkeypatch, working=("h264_nvenc",))
    assert h264.choose(program, True) == ("h264_nvenc", ())


def test_wanted_and_unavailable_warns_and_uses_the_processor(monkeypatch, program):
    answers(monkeypatch)
    assert h264.choose(program, True) == ("", (h264.NOT_USED,))


class Failure(Exception):
    pass


class Stopped(Failure):
    pass


def test_fallback_is_not_used_when_the_card_works():
    calls = []
    result = h264.with_fallback(lambda e: calls.append(e) or 7, "h264_nvenc", errors=(Failure,))
    assert result == (7, ()) and calls == ["h264_nvenc"]


def test_without_encoder_there_is_one_attempt_and_no_warning():
    calls = []
    result = h264.with_fallback(lambda e: calls.append(e) or 7, "", errors=(Failure,))
    assert result == (7, ()) and calls == [""]


def test_failure_on_the_card_redoes_on_the_processor_and_warns():
    calls = []

    def attempt(encoder: str) -> str:
        calls.append(encoder)
        if encoder:
            raise Failure("sem memória de vídeo")
        return "feito"

    assert h264.with_fallback(attempt, "h264_nvenc", errors=(Failure,)) == (
        "feito",
        (h264.FELL_BACK,),
    )
    assert calls == ["h264_nvenc", ""]


def test_failure_on_the_processor_too_is_the_error_shown():
    def attempt(encoder: str) -> str:
        raise Failure("placa" if encoder else "arquivo corrompido")

    with pytest.raises(Failure, match="arquivo corrompido"):
        h264.with_fallback(attempt, "h264_nvenc", errors=(Failure,))


def test_cancelling_is_never_retried():
    calls = []

    def attempt(encoder: str) -> str:
        calls.append(encoder)
        raise Stopped("cancelado")

    with pytest.raises(Stopped):
        h264.with_fallback(attempt, "h264_nvenc", errors=(Failure,), cancelled=(Stopped,))
    assert calls == ["h264_nvenc"]


def test_unexpected_error_is_not_swallowed():
    def attempt(encoder: str) -> str:
        raise KeyError("defeito do programa")

    with pytest.raises(KeyError):
        h264.with_fallback(attempt, "h264_nvenc", errors=(Failure,))
