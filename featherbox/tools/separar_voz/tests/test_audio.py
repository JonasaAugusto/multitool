"""Leitura e gravação com o ffmpeg de verdade; sem ele na máquina, só esses casos são pulados.

A música é gerada na hora e lida de volta por um ffmpeg chamado aqui, sem usar a ferramenta.
"""

from __future__ import annotations

import errno
import functools
import hashlib
import json
import subprocess
import threading
import wave
from pathlib import Path

import numpy as np
import pytest

from featherbox_kit import media
from featherbox_kit.files import saving_to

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


GENERATED: dict[tuple, bytes] = {}


def generated(path: Path, *channels: str, rate: int = RATE, seconds: float = 4, options=()) -> Path:
    """Arquivo com uma expressão do ffmpeg por canal. O mesmo som só é gerado uma vez."""
    source = f"aevalsrc='{'|'.join(channels or (PULSE, '0'))}':s={rate}:d={seconds}"
    key = (source, path.suffix, *options)
    if key not in GENERATED:
        ffmpeg("-f", "lavfi", "-i", source, *options, path)
        GENERATED[key] = path.read_bytes()
    else:
        path.write_bytes(GENERATED[key])
    return path


def silence(path: Path, seconds: int) -> Path:
    """WAV mono de 8 kHz, feito sem o ffmpeg: para os casos em que só a duração importa."""
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(8_000)
        file.writeframes(bytes(2 * 8_000 * seconds))
    return path


@pytest.fixture(autouse=True)
def originals_stay_the_same(monkeypatch):
    """Em todos os casos, o arquivo lido termina com o mesmo conteúdo."""
    before, real = {}, audio.extract

    def extract(source, *arguments, **options):
        before.setdefault(source, digest(source))
        return real(source, *arguments, **options)

    monkeypatch.setattr(audio, "extract", extract)
    yield
    assert {path: digest(path) for path in before} == before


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
def test_excerpt_of_a_file_longer_than_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "MAX_SECONDS", 2)
    file = generated(tmp_path / "a.wav")
    assert audio.extract(file, tmp_path, start=2.5, seconds=1).samples == RATE
    assert "limite" in refused(file, tmp_path / "t", start=1)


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
    assert audio.MAX_SECONDS == 3_600
    file = silence(tmp_path / "a.wav", 3_601)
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
    file = silence(tmp_path / "a.wav", 1_800)
    cancel = threading.Event()
    cancel_midway(monkeypatch, cancel)
    folder = tmp_path / "t"
    folder.mkdir()
    with pytest.raises(audio.Cancelled):
        audio.extract(file, folder, cancel=cancel)
    # No Windows, um ffmpeg vivo ainda seguraria o arquivo, e ele não seria apagado.
    assert not list(folder.iterdir())


# -- gravação --
MUSIC = ("0.4*sin(2000*t)+0.2*(random(0)-0.5)", "0.3*sin(900*t)")


def separated(song: audio.Song, gain: float = 0.5) -> Path:
    """Voz falsa: a música com outro volume."""
    path = song.path.with_name("voz.f32")
    (raw(song) * np.float32(gain)).astype("<f4").tofile(path)
    return path


def store(song, vocals, folder: Path, format="wav", title="a", **options):
    """Grava como a ferramenta fará: dois ``saving_to`` publicados só no fim."""
    voice, rest = (folder / name for name in audio.names(title, format))
    with saving_to(voice) as first, saving_to(rest) as second:
        notes = audio.save(song, vocals, first, second, format, **options)
    return audio.Saved(voice, rest, notes)


def decoded(path: Path, channels: int = 2) -> np.ndarray:
    return np.frombuffer(ffmpeg("-i", path, "-f", "f32le", "-"), "<f4").reshape(-1, channels)


def details(path: Path) -> dict:
    command = [TOOLS.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json"]
    return json.loads(subprocess.run([*command, path], check=True, capture_output=True).stdout)


@pytest.fixture
def work(tmp_path) -> Path:
    folder = tmp_path / "trabalho"
    folder.mkdir()
    return folder


@pytest.fixture
def out(tmp_path) -> Path:
    folder = tmp_path / "saida"
    folder.mkdir()
    return folder


@needs_ffmpeg
def test_the_two_tracks_add_up_to_the_song(tmp_path, work, out):
    # Mais longa que um trecho de leitura, para passar pela emenda deles.
    file = generated(tmp_path / "a.wav", *MUSIC, seconds=23.4)
    before = digest(file)
    song = audio.extract(file, work)
    vocals = separated(song, 0.3)
    music = decoded(file)
    for format in ("wav", "flac"):
        done = []
        saved = store(song, vocals, out, format, on_progress=done.append)
        voice, rest = decoded(saved.vocals), decoded(saved.instrumental)
        assert voice.shape == rest.shape == music.shape
        assert np.abs(voice + rest - music).max() <= 1e-4
        assert np.abs(voice - music * 0.3).max() <= 1e-4
        assert saved.notes == () and done == sorted(done) and done[-1] == pytest.approx(1)
        assert sorted(work.iterdir()) == sorted([song.path, vocals])  # o cru temporário saiu
        stream = details(saved.vocals)["streams"][0]
        assert int(stream.get("bits_per_raw_sample") or stream["bits_per_sample"]) == 24
    assert digest(file) == before


@needs_ffmpeg
def test_mp3(tmp_path, work, out):
    if "libmp3lame" not in encoders():
        pytest.skip("ffmpeg sem libmp3lame")
    song = audio.extract(generated(tmp_path / "a.wav", *MUSIC), work)
    saved = store(song, separated(song), out, "mp3")
    for path in (saved.vocals, saved.instrumental):
        assert abs(len(decoded(path)) - song.samples) <= 0.05 * RATE
        assert int(details(path)["streams"][0]["bit_rate"]) == 320_000
    both = decoded(saved.vocals) + decoded(saved.instrumental)
    size = min(len(both), song.samples)
    assert np.sqrt(np.mean((both[:size] - raw(song)[:size]) ** 2)) < 0.05


@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".flac", ".mp3", ".ogg"])
def test_only_title_and_artist_are_copied(tmp_path, work, out, suffix):
    if KINDS[suffix][0] not in encoders():
        pytest.skip(f"ffmpeg sem {KINDS[suffix][0]}")
    tags = {"title": "Canção à noite", "artist": "Zé & Cia", "comment": "segredo", "lyrics": "la"}
    options = [part for key, value in tags.items() for part in ("-metadata", f"{key}={value}")]
    codec = ("-c:a", *KINDS[suffix])
    song = audio.extract(
        generated(tmp_path / f"a{suffix}", *MUSIC, seconds=1, options=(*codec, *options)), work
    )
    for format in ("wav", "flac", "mp3") if suffix == ".flac" else ("wav",):
        saved = store(song, separated(song), out, format)
        for path in (saved.vocals, saved.instrumental):
            text = json.dumps(details(path), ensure_ascii=False)
            assert "Canção à noite" in text and "Zé & Cia" in text and "segredo" not in text


@needs_ffmpeg
def test_mono_song_gives_mono_tracks(tmp_path, work, out):
    file = generated(tmp_path / "a.wav", MUSIC[0])
    song = audio.extract(file, work)
    vocals = song.path.with_name("voz.f32")
    # O modelo pode devolver lados diferentes mesmo com a música igual nos dois.
    (raw(song) * np.array([0.2, 0.6], np.float32)).astype("<f4").tofile(vocals)
    saved = store(song, vocals, out)
    voice, rest = decoded(saved.vocals, 1), decoded(saved.instrumental, 1)
    assert details(saved.vocals)["streams"][0]["channels"] == 1
    assert np.abs(voice + rest - decoded(file, 1)).max() <= 1e-4


@needs_ffmpeg
def test_excerpt_is_only_saved_when_asked(tmp_path, work, out):
    song = audio.extract(generated(tmp_path / "a.wav", *MUSIC), work, start=1, seconds=1)
    vocals = separated(song)
    with pytest.raises(audio.AudioError, match="só um trecho"):
        store(song, vocals, out)
    assert not list(out.iterdir())
    assert len(decoded(store(song, vocals, out, excerpt=True).vocals)) == RATE


@needs_ffmpeg
def test_refused_destinations(tmp_path, work, out):
    file = generated(tmp_path / "a.wav", *MUSIC, seconds=0.5)
    song = audio.extract(file, work)
    vocals, free, busy = separated(song), out / "1.wav", out / "2.wav"
    busy.write_bytes(b"de outra pessoa")
    link = out / "3.wav"
    link.hardlink_to(file)
    before = {path: digest(path) for path in (file, vocals, song.path, busy)}
    for other, reason in [
        (free, "nomes diferentes"),
        (file, "original nunca"),
        (link, "original nunca"),
        (vocals, "em uso"),
        (song.path, "em uso"),
        (busy, "já existe"),
        (out / "2.mp3", "terminar em .wav"),
    ]:
        for pair in ((free, other), (other, free)):
            with pytest.raises(audio.AudioError, match=reason):
                audio.save(song, vocals, *pair, "wav")
            assert not free.exists()
    assert {path: digest(path) for path in before} == before


@needs_ffmpeg
def test_voice_of_another_size_or_invalid(tmp_path, work, out):
    song = audio.extract(generated(tmp_path / "a.wav", *MUSIC, seconds=0.5), work)
    vocals = separated(song)
    data = vocals.read_bytes()
    vocals.write_bytes(data[:-8])
    with pytest.raises(audio.AudioError, match="duração da música"):
        store(song, vocals, out)
    vocals.write_bytes(np.full(song.samples * 2, np.nan, "<f4").tobytes())
    with pytest.raises(audio.AudioError, match="valores inválidos"):
        store(song, vocals, out)
    assert not list(out.iterdir()) and len(list(work.iterdir())) == 2


@needs_ffmpeg
@pytest.mark.parametrize(("call", "track"), [(1, "da voz"), (2, "do instrumental")])
def test_failure_says_which_track_and_leaves_nothing(tmp_path, work, out, monkeypatch, call, track):
    file = generated(tmp_path / "a.wav", *MUSIC, seconds=0.5)
    song = audio.extract(file, work)
    vocals = separated(song)
    before, real, calls = digest(file), media.run, []

    def run(tools, arguments, **options):
        calls.append(1)
        if len(calls) == call:
            Path(arguments[-1]).write_bytes(b"pela metade")
            raise media.MediaError("Não há espaço em disco suficiente.")
        return real(tools, arguments, **options)

    monkeypatch.setattr(audio.media, "run", run)
    voice, rest = out / "1.wav", out / "2.wav"
    with pytest.raises(audio.AudioError, match=f"{track} falhou.*Libere espaço"):
        audio.save(song, vocals, voice, rest, "wav")
    assert not list(out.iterdir()) and len(list(work.iterdir())) == 2
    assert digest(file) == before


@needs_ffmpeg
def test_no_space_for_the_temporary_file(tmp_path, work, out, monkeypatch):
    song = audio.extract(generated(tmp_path / "a.wav", *MUSIC, seconds=0.5), work)
    vocals = separated(song)

    def full(song, vocals, destination, *_):
        destination.write_bytes(b"pela metade")
        raise OSError(errno.ENOSPC, "No space left", str(destination))

    monkeypatch.setattr(audio, "_subtract", full)
    with pytest.raises(audio.AudioError, match="Libere espaço"):
        store(song, vocals, out)
    monkeypatch.setattr(media.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 10})())
    with pytest.raises(audio.AudioError, match="espaço em disco"):
        store(song, vocals, out)
    assert not list(out.iterdir()) and len(list(work.iterdir())) == 2


@needs_ffmpeg
@pytest.mark.parametrize("call", [0, 1, 2])  # na conta, na voz e no instrumental
def test_cancel_while_saving(tmp_path, work, out, monkeypatch, call):
    song = audio.extract(generated(tmp_path / "a.wav", *MUSIC, seconds=30), work)
    vocals, cancel = separated(song), threading.Event()
    options = {}
    if call:
        cancel_midway(monkeypatch, cancel, call)
    else:
        options["on_progress"] = lambda _: cancel.set()
    with pytest.raises(audio.Cancelled):
        store(song, vocals, out, "flac", cancel=cancel, **options)
    assert not list(out.iterdir()) and len(list(work.iterdir())) == 2


# -- volume --
@needs_ffmpeg
def test_both_tracks_are_lowered_by_the_same_gain(tmp_path, work, out):
    """O ganho é aplicado antes de codificar: um caso em cada formato basta."""
    float_wav = ("-c:a", "pcm_f32le")
    file = generated(tmp_path / "a.wav", "1.3*sin(2000*t)", "0.2*sin(900*t)", options=float_wav)
    song = audio.extract(file, work)
    saved = store(song, separated(song, 0), out, "wav")  # sem voz: tudo é instrumental
    music, rest = raw(song), decoded(saved.instrumental)
    peak = np.abs(music).max()
    assert "2,3 dB" in saved.notes[0]
    assert np.abs(rest - music / peak).max() <= 1e-4 and not decoded(saved.vocals).any()
    # O pico pode estar só na voz: o instrumental baixa junto.
    saved = store(song, separated(song, 0.9), out, "flac")
    voice, rest = decoded(saved.vocals), decoded(saved.instrumental)
    assert np.abs(voice + rest - music / (0.9 * peak)).max() <= 1e-4
    assert np.abs(rest - music * 0.1 / (0.9 * peak)).max() <= 1e-4


@needs_ffmpeg
def test_volume_of_mono_counts_the_saved_channel(tmp_path, work, out):
    song = audio.extract(generated(tmp_path / "a.wav", "0.9*sin(2000*t)", seconds=1), work)
    vocals = song.path.with_name("voz.f32")
    # Um lado passa de 1, mas a média, que é o que se grava, não.
    (raw(song) * np.array([1.2, 0.2], np.float32)).astype("<f4").tofile(vocals)
    assert store(song, vocals, out).notes == ()


@pytest.mark.parametrize(
    ("gain", "text"), [(1 / 1.3, "2,3 dB"), (0.5, "6,0 dB"), (0.999, "menos de 0,1 dB")]
)
def test_note_tells_how_much(gain, text):
    assert text in audio._gain_note(gain)[0]


# -- amostra --
def synthetic(folder: Path, music: np.ndarray, voice: np.ndarray, mono=False):
    """Música e voz cruas feitas aqui, sem ffmpeg."""
    path, vocals = folder / "musica.f32", folder / "voz.f32"
    music.astype("<f4").tofile(path)
    voice.astype("<f4").tofile(vocals)
    info = media.Info(folder / "a.wav", "wav", 0.0, len(music) / RATE, 1, ())
    return audio.Song(path, len(music), info, mono, (), False), vocals


def heard(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as file:
        assert (file.getframerate(), file.getsampwidth()) == (RATE, 2)
        data = np.frombuffer(file.readframes(file.getnframes()), "<i2")
        return data.reshape(-1, file.getnchannels()) / 32_767


def noise(seconds: float) -> np.ndarray:
    size = (int(seconds * RATE), 2)
    return np.random.default_rng(7).uniform(-0.9, 0.9, size).astype(np.float32)


def test_sample_of_each_sound(work, out):
    music = noise(3)
    song, vocals = synthetic(work, music, music * 0.25)
    for name, gain in [("musica", 1), ("voz", 0.25), ("instrumental", 0.75)]:
        path = audio.sample(song, vocals, name, out / f"{name}.wav", start=1, seconds=1)
        assert np.abs(heard(path) - music[RATE : 2 * RATE] * gain).max() <= 2e-5
    with pytest.raises(ValueError, match="outra"):
        audio.sample(song, vocals, "outra", out / "x.wav")


def test_loud_sample_keeps_the_proportion_between_sounds(work, out):
    music = noise(0.1) * 2
    song, vocals = synthetic(work, music, music * 0.5, mono=True)
    parts = {name: heard(audio.sample(song, vocals, name, out / name)) for name in audio.SOUNDS}
    assert parts["musica"].shape[1] == 1 and np.abs(parts["musica"]).max() == 1
    assert np.abs(parts["voz"] + parts["instrumental"] - parts["musica"]).max() <= 1e-4


def test_sample_limits(work, out):
    song, vocals = synthetic(work, np.zeros((31 * RATE, 2)), np.zeros((31 * RATE, 2)))
    assert len(heard(audio.sample(song, vocals, "voz", out / "1.wav", seconds=99))) == 30 * RATE
    assert len(heard(audio.sample(song, vocals, "voz", out / "2.wav", start=30))) == RATE
    for start, seconds in [(-1, 1), (0, 0), (float("nan"), 1), (31, 1)]:
        with pytest.raises(audio.AudioError, match="trecho"):
            audio.sample(song, vocals, "voz", out / "3.wav", start=start, seconds=seconds)
    assert not (out / "3.wav").exists()


def test_sample_never_overwrites_and_leaves_no_partial(work, out, monkeypatch):
    song, vocals = synthetic(work, noise(0.1), noise(0.1))
    busy = out / "1.wav"
    busy.write_bytes(b"de outra pessoa")
    for path in (busy, song.path, vocals):
        before = digest(path)
        with pytest.raises(audio.AudioError, match="já existe"):
            audio.sample(song, vocals, "voz", path)
        assert digest(path) == before

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left", str(out))

    monkeypatch.setattr(wave.Wave_write, "writeframes", full)
    with pytest.raises(audio.AudioError, match="Libere espaço"):
        audio.sample(song, vocals, "voz", out / "2.wav")
    assert list(out.iterdir()) == [busy]


# -- nomes --
@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Canção à noite", "Canção à noite"),
        ('AC/DC: "Ao vivo"?', "AC DC Ao vivo"),
        ("..\\..\\fora", "fora"),
        ("a\nb\0c\u202egpj", "a b c gpj"),
        ("fim. . ", "fim"),
        ("CON", "_CON"),
        ("com1.x", "_com1.x"),
        ("Contos", "Contos"),
        ("???", "música"),
        ("", "música"),
    ],
)
def test_names(title, expected):
    names = (f"{expected} - voz.wav", f"{expected} - instrumental.wav")
    assert audio.names(title, "wav") == names


def test_names_of_an_excerpt_and_of_a_long_title():
    assert audio.names("a", "mp3", excerpt=True)[0] == "a - trecho - voz.mp3"
    for name in audio.names("ç🎵" * 200, "flac", excerpt=True):
        assert len(name.encode()) <= 255 and "\ufffd" not in name


def test_default_format_is_wav():
    assert list(audio.FORMATS) == ["wav", "flac", "mp3"]
    assert audio.names("a")[0].endswith(".wav")
