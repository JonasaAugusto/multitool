"""Áudio e vídeo com o ffmpeg de verdade; sem ele na máquina, estes casos são pulados.

A sincronia é medida sem usar a ferramenta: um estalo no som é procurado na saída decodificada, e o
instante dele é comparado com o do primeiro quadro do vídeo.
"""

import hashlib
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from featherbox_kit import media

from .. import logic

try:
    TOOLS = media.find_tools()
except media.MediaError:
    TOOLS = None
pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")

RATE = 48_000
PULSE = 96_000  # amostra do estalo: 2 s


def ffmpeg(*arguments) -> bytes:
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y", *map(str, arguments)]
    return subprocess.run(command, check=True, capture_output=True).stdout


def digest(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def click(channels: int = 1, seconds: float = 4, rate: int = RATE) -> str:
    """Silêncio com um estalo de 1 ms aos 2 s, só no primeiro canal."""
    signal = "if(between(t,2,2.001),0.8,0)"
    return f"aevalsrc='{'|'.join([signal, *['0'] * (channels - 1)])}':s={rate}:d={seconds}"


def sound(path: Path, *options, source: str = "") -> Path:
    ffmpeg("-f", "lavfi", "-i", source or click(), *options, path)
    return path


def samples(audio: logic.Audio, path: Path | None = None) -> np.ndarray:
    return np.fromfile(path or audio.path, "<f4").reshape(-1, audio.channels)


def onset(wave: np.ndarray) -> int:
    """Primeira amostra acima da metade do pico."""
    level = np.abs(wave)
    return int(np.argmax(level > level.max() / 2))


# -- extração --
def test_sample_zero_is_the_start_of_the_track(tmp_path):
    file = sound(tmp_path / "a.wav", source=click(2))
    before = digest(file)
    status = logic.Status()
    audio = logic.extract(file, tmp_path, status=status)
    wave = samples(audio)
    assert (audio.channels, audio.samples, wave.shape) == (2, 4 * RATE, (4 * RATE, 2))
    assert onset(wave[:, 0]) == PULSE and not wave[:, 1].any()
    assert (status.stage, status.fraction) == ("Extraindo o som", 1.0)
    assert digest(file) == before


def test_holes_become_silence(tmp_path):
    file = tmp_path / "a.mkv"
    # Sem o pedaço entre 0,5 e 1,5 s, mas com os instantes do resto intactos.
    cut = "aselect='not(between(t,0.5,1.5))'"
    ffmpeg("-f", "lavfi", "-i", click(), "-af", cut, "-c:a", "pcm_s16le", file)
    audio = logic.extract(file, tmp_path)
    assert abs(onset(samples(audio)[:, 0]) - PULSE) <= 48


def test_excerpt(tmp_path):
    file = sound(tmp_path / "a.wav")
    audio = logic.extract(file, tmp_path, start=1.5, seconds=1)
    assert audio.excerpt and audio.samples == RATE
    assert onset(samples(audio)[:, 0]) == RATE // 2
    assert logic.extract(file, tmp_path, start=3.5, seconds=99).samples == RATE // 2
    with pytest.raises(logic.NoiseError, match="depois do final"):
        logic.extract(file, tmp_path, start=4, seconds=1)


@pytest.mark.parametrize("track", [-1, 1])
def test_track_that_does_not_exist(tmp_path, track):
    with pytest.raises(logic.NoiseError, match="faixa de som"):
        logic.extract(sound(tmp_path / "a.wav"), tmp_path, track=track)


def test_video_without_sound(tmp_path):
    file = tmp_path / "a.mkv"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=1", "-c:v", "ffv1", file)
    with pytest.raises(logic.NoiseError, match="não tem som"):
        logic.extract(file, tmp_path)


def test_disguised_list_is_not_followed(tmp_path):
    sound(tmp_path / "segredo.wav")
    file = tmp_path / "a.mp3"
    file.write_text("ffconcat version 1.0\nfile segredo.wav\n")
    with pytest.raises(logic.NoiseError, match="corrompido"):
        logic.extract(file, tmp_path)
    assert not (tmp_path / "original.f32").exists()


def test_cancel_during_extraction(tmp_path):
    file = sound(tmp_path / "a.wav", source=click(2, 600))
    cancel, status = threading.Event(), logic.Status()
    real = media.run

    def run(*arguments, on_progress, **options):
        def follow(fraction):
            cancel.set()
            on_progress(fraction)

        return real(*arguments, on_progress=follow, **options)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(logic.media, "run", run)
        with pytest.raises(logic.Cancelled):
            logic.extract(file, tmp_path, status=status, cancel=cancel)
    assert [path.name for path in tmp_path.iterdir()] == ["a.wav"]


# -- método rápido --
def test_fast_method_keeps_every_sample_in_place(tmp_path):
    noisy = "aevalsrc='if(between(t,2,2.001),0.8,(random(0)-0.5)/50)|0':s=48000:d=4"
    audio = logic.extract(sound(tmp_path / "a.wav", source=noisy), tmp_path)
    status = logic.Status()
    treated = samples(audio, logic.clean(audio, tmp_path, method="rapido", status=status))
    before = samples(audio)
    assert treated.shape == before.shape and onset(treated[:, 0]) == PULSE
    quiet = slice(RATE, PULSE - 4800)
    assert treated[quiet, 0].std() < before[quiet, 0].std() * 0.5
    assert np.abs(treated[:, 1]).max() < 1e-4  # o canal em silêncio não recebe nada do outro
    assert (status.stage, status.fraction) == ("Reduzindo o ruído", 1.0)


@pytest.mark.parametrize("seconds", [0.01, 0.5])  # mais curto que o atraso do filtro
def test_fast_method_with_a_short_sound(tmp_path, seconds):
    file = sound(tmp_path / "a.wav", source=f"sine=440:r=48000:d={seconds}")
    audio = logic.extract(file, tmp_path)
    assert samples(audio, logic.clean(audio, tmp_path, method="rapido")).size == RATE * seconds
