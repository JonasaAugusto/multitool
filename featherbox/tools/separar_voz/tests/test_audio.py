"""Leitura e gravação com o ffmpeg de verdade; sem ele na máquina, só esses casos são pulados.

A música é gerada na hora e lida de volta por um ffmpeg chamado aqui, sem usar a ferramenta.
"""

from __future__ import annotations

import errno
import functools
import hashlib
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from featherbox_kit import media

from .. import audio
from ..engine import RATE

try:
    TOOLS = media.find_tools()
except media.MediaError:
    TOOLS = None
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")

PULSE = "if(between(t,2,2.001),0.8,0)"  # estalo de 1 ms aos 2 s


def ffmpeg(*arguments) -> bytes:
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y", *map(str, arguments)]
    return subprocess.run(command, check=True, capture_output=True).stdout


@functools.cache
def encoders() -> str:
    return ffmpeg("-encoders").decode()


def digest(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def generated(path: Path, *channels: str, rate: int = RATE, seconds: float = 4, options=()) -> Path:
    """Arquivo com uma expressão do ffmpeg por canal."""
    source = f"aevalsrc='{'|'.join(channels or (PULSE, '0'))}':s={rate}:d={seconds}"
    ffmpeg("-f", "lavfi", "-i", source, *options, path)
    return path


def raw(song: audio.Song) -> np.ndarray:
    return np.fromfile(song.path, "<f4").reshape(-1, 2)


def onset(wave: np.ndarray) -> int:
    """Primeira amostra acima da metade do pico."""
    level = np.abs(wave)
    return int(np.argmax(level > level.max() / 2))


def cancel_midway(monkeypatch, cancel: threading.Event, call: int = 1) -> None:
    """Pede o cancelamento no primeiro andamento da chamada ``call`` do ffmpeg."""
    real, calls = media.run, []

    def run(*arguments, on_progress=None, **options):
        calls.append(1)

        def follow(fraction):
            if len(calls) == call:
                cancel.set()
            if on_progress:
                on_progress(fraction)

        return real(*arguments, on_progress=follow, **options)

    monkeypatch.setattr(audio.media, "run", run)


# -- leitura --
KINDS = {
    ".wav": ("pcm_s16le",),
    ".flac": ("flac",),
    ".mp3": ("libmp3lame", "-b:a", "192k"),
    ".m4a": ("aac", "-b:a", "192k"),
    ".ogg": ("libvorbis",),
}


@needs_ffmpeg
@pytest.mark.parametrize("suffix", KINDS)
@pytest.mark.parametrize("rate", [RATE, 48_000])
def test_common_formats(tmp_path, suffix, rate):
    codec, *options = KINDS[suffix]
    if codec not in encoders():
        pytest.skip(f"ffmpeg sem {codec}")
    file = generated(tmp_path / f"a{suffix}", rate=rate, options=("-c:a", codec, *options))
    before = digest(file)
    done = []
    song = audio.extract(file, tmp_path, on_progress=done.append)
    wave = raw(song)
    assert len(wave) == song.samples and abs(song.samples - 4 * RATE) <= 0.05 * RATE
    assert abs(onset(wave[:, 0]) - 2 * RATE) <= 0.002 * RATE
    assert np.abs(wave[:, 1]).max() < 0.05 < 0.3 < np.abs(wave[:, 0]).max()
    assert (song.mono, song.excerpt) == (False, False)
    assert bool(song.notes) == (rate != RATE)
    assert done == sorted(done) and done[-1] == 1.0
    assert digest(file) == before


@needs_ffmpeg
def test_video_gives_its_sound(tmp_path):
    file = tmp_path / "a.mp4"
    picture = ("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=4", "-c:v", "mpeg4")
    generated(file, options=(*picture, "-c:a", "aac"))
    song = audio.extract(file, tmp_path)
    assert abs(song.samples - 4 * RATE) <= 0.05 * RATE
    assert abs(onset(raw(song)[:, 0]) - 2 * RATE) <= 0.002 * RATE


@needs_ffmpeg
def test_mono_is_repeated_at_the_same_volume(tmp_path):
    song = audio.extract(generated(tmp_path / "a.wav", PULSE), tmp_path)
    wave = raw(song)
    assert song.mono and not song.notes
    assert (wave[:, 0] == wave[:, 1]).all()
    assert wave.max() == pytest.approx(0.8, abs=1e-3)


@needs_ffmpeg
def test_many_channels_become_stereo(tmp_path):
    song = audio.extract(generated(tmp_path / "a.wav", *["0"] * 2, PULSE, *["0"] * 3), tmp_path)
    wave = raw(song)
    assert "6 canais" in song.notes[0] and not song.mono
    assert wave[:, 0].max() == wave[:, 1].max() > 0.2  # o canal do centro vai para os dois lados


@needs_ffmpeg
def test_too_many_channels(tmp_path):
    file = generated(tmp_path / "a.wav", *["0"] * 10, seconds=0.1)
    with pytest.raises(audio.AudioError, match="10 canais"):
        audio.extract(file, tmp_path)


@needs_ffmpeg
def test_holes_become_silence(tmp_path):
    file = tmp_path / "a.mkv"
    # Sem o pedaço entre 0,5 e 1,5 s, mas com os instantes do resto intactos.
    generated(file, options=("-af", "aselect='not(between(t,0.5,1.5))'", "-c:a", "pcm_s16le"))
    assert abs(onset(raw(audio.extract(file, tmp_path))[:, 0]) - 2 * RATE) <= 0.002 * RATE


@needs_ffmpeg
def test_values_above_one_are_kept(tmp_path):
    file = generated(tmp_path / "a.wav", "1.3*sin(2000*t)", "0", options=("-c:a", "pcm_f32le"))
    assert raw(audio.extract(file, tmp_path)).max() == pytest.approx(1.3, abs=1e-3)


@needs_ffmpeg
def test_chosen_track(tmp_path):
    first, second = generated(tmp_path / "1.wav", "0"), generated(tmp_path / "2.wav", PULSE)
    file = tmp_path / "a.mka"
    ffmpeg("-i", first, "-i", second, "-map", "0", "-map", "1", file)
    song = audio.extract(file, tmp_path, track=1)
    assert raw(song).max() > 0.5 and "faixa de som 2, de 2" in song.notes[0]
    for track in (-1, 2):
        with pytest.raises(audio.AudioError, match="faixa de som"):
            audio.extract(file, tmp_path, track=track)


@needs_ffmpeg
def test_two_readings_do_not_overwrite_each_other(tmp_path):
    file = generated(tmp_path / "a.wav", seconds=0.1)
    assert audio.extract(file, tmp_path).path != audio.extract(file, tmp_path).path


@needs_ffmpeg
def test_file_cut_in_the_middle_is_reported(tmp_path):
    file = generated(tmp_path / "a.flac", "random(0)-0.5", "0")
    file.write_bytes(file.read_bytes()[: file.stat().st_size // 2])
    song = audio.extract(file, tmp_path)
    assert song.samples < 3 * RATE and "incompleto" in song.notes[-1]


# -- trecho --
@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".wav", ".mp3", ".m4a"])
def test_excerpt_starts_in_the_right_place(tmp_path, suffix):
    pulse = "if(between(t,12,12.001),0.8,0)"
    song = audio.extract(
        generated(tmp_path / f"a{suffix}", pulse, "0", seconds=40), tmp_path, start=10, seconds=20
    )
    assert song.excerpt and not song.notes and song.samples == 20 * RATE
    assert abs(onset(raw(song)[:, 0]) - 2 * RATE) <= 0.002 * RATE


@needs_ffmpeg
def test_excerpt_is_the_same_piece_of_the_whole_song(tmp_path):
    file = generated(tmp_path / "a.flac", "random(0)-0.5", "random(1)-0.5")
    whole = raw(audio.extract(file, tmp_path))
    song = audio.extract(file, tmp_path, start=1.5, seconds=1)
    assert np.array_equal(raw(song), whole[RATE * 3 // 2 : RATE * 5 // 2])


@needs_ffmpeg
def test_excerpt_goes_at_most_to_the_end(tmp_path):
    file = generated(tmp_path / "a.wav")
    for seconds in (None, 99):
        song = audio.extract(file, tmp_path, start=3.5, seconds=seconds)
        assert song.excerpt and song.samples == RATE // 2


@needs_ffmpeg
def test_excerpt_of_a_file_longer_than_the_limit(tmp_path):
    file = generated(tmp_path / "a.wav", "0", rate=8_000, seconds=3_700)
    assert audio.extract(file, tmp_path, start=3_650, seconds=1).samples == RATE
    assert "mais de 1 hora" in refused(file, tmp_path / "t", start=10)


@needs_ffmpeg
def test_invalid_excerpt(tmp_path):
    file = generated(tmp_path / "a.wav", seconds=1)
    nan = float("nan")
    for start, seconds in [(-1, 1), (0, 0), (0, -1), (nan, 1), (0, nan), (0, float("inf"))]:
        assert "não é válido" in refused(file, tmp_path / "t", start=start, seconds=seconds)
    assert "depois do final" in refused(file, tmp_path / "t", start=1, seconds=1)


# -- recusas --
def refused(source: Path, folder: Path, **options) -> str:
    """A mensagem da recusa, conferindo que nada ficou na pasta e que ela não mostra o caminho."""
    folder.mkdir(exist_ok=True)
    with pytest.raises(audio.AudioError) as caught:
        audio.extract(source, folder, **options)
    assert not list(folder.iterdir())
    assert str(source) not in str(caught.value)
    return str(caught.value)


@needs_ffmpeg
def test_file_without_sound(tmp_path):
    file = tmp_path / "a.mkv"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=1", "-c:v", "ffv1", file)
    assert "não tem som" in refused(file, tmp_path / "t")


@needs_ffmpeg
def test_more_than_one_hour(tmp_path):
    file = generated(tmp_path / "a.wav", "0", rate=8_000, seconds=3_601)
    assert "mais de 1 hora" in refused(file, tmp_path / "t")


@needs_ffmpeg
def test_more_than_one_hour_even_if_the_file_lies(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "MAX_SECONDS", 2)
    file = generated(tmp_path / "a.wav")
    real = media.probe

    def probe(*arguments):
        info = real(*arguments)
        object.__setattr__(info, "duration", 1.0)
        return info

    monkeypatch.setattr(audio.media, "probe", probe)
    assert "limite" in refused(file, tmp_path / "t")


@needs_ffmpeg
@pytest.mark.parametrize(
    "content", [b"nada de som aqui" * 99, b"ffconcat version 1.0\nfile segredo.wav\n"]
)
def test_corrupted_file_and_disguised_list(tmp_path, content):
    generated(tmp_path / "segredo.wav")
    file = tmp_path / "a.mp3"
    file.write_bytes(content)
    message = refused(file, tmp_path / "t")
    assert "corrompido" in message and "converta-o" in message


@needs_ffmpeg
def test_every_input_has_the_limits_of_the_kit(tmp_path, monkeypatch):
    seen, real = [], media.run

    def run(tools, arguments, **options):
        seen.append(list(arguments))
        return real(tools, arguments, **options)

    monkeypatch.setattr(audio.media, "run", run)
    file = generated(tmp_path / "a.wav", seconds=0.1)
    audio.extract(file, tmp_path)
    limits = media.input_arguments(file)
    assert [arguments[: len(limits)] for arguments in seen] == [limits]


@needs_ffmpeg
def test_no_space_before_or_during_reading(tmp_path, monkeypatch):
    file = generated(tmp_path / "a.wav", seconds=0.1)

    def full(tools, arguments, **options):
        Path(arguments[-1]).write_bytes(b"parcial")
        raise media.MediaError("Não há espaço em disco suficiente.")

    with monkeypatch.context() as patch:
        patch.setattr(audio.media, "run", full)
        assert "Libere espaço" in refused(file, tmp_path / "t")

        def full_in_python(*_, **__):
            raise OSError(errno.ENOSPC, "No space left", str(file))

        patch.setattr(audio.media, "run", full_in_python)
        assert "Libere espaço" in refused(file, tmp_path / "t")
    monkeypatch.setattr(media.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 10})())
    assert "espaço em disco" in refused(file, tmp_path / "t")


def test_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "find_program", lambda _: None)
    file = tmp_path / "a.wav"
    file.write_bytes(b"x")
    assert "winget install" in refused(file, tmp_path / "t")


@needs_ffmpeg
def test_cancel_while_reading(tmp_path, monkeypatch):
    file = generated(tmp_path / "a.wav", "0", "0", rate=48_000, seconds=900)
    cancel = threading.Event()
    cancel_midway(monkeypatch, cancel)
    folder = tmp_path / "t"
    folder.mkdir()
    with pytest.raises(audio.Cancelled):
        audio.extract(file, folder, cancel=cancel)
    # No Windows, um ffmpeg vivo ainda seguraria o arquivo, e ele não seria apagado.
    assert not list(folder.iterdir())
