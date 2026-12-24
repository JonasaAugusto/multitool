"""Áudio e vídeo com o ffmpeg de verdade; sem ele na máquina, estes casos são pulados.

A sincronia é medida sem usar a ferramenta: um estalo no som é procurado na saída decodificada, e o
instante dele é comparado com o do primeiro quadro do vídeo.
"""

import functools
import hashlib
import json
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pytest

from featherbox_kit import media
from featherbox_kit.files import saving_to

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


@functools.cache
def encoders() -> str:
    return ffmpeg("-encoders").decode()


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


def test_track_that_does_not_exist(tmp_path):
    file = sound(tmp_path / "a.wav")
    for track in (-1, 1):
        with pytest.raises(logic.NoiseError, match="faixa de som"):
            logic.extract(file, tmp_path, track=track)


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
    file = sound(tmp_path / "a.wav", source="anullsrc=cl=stereo:r=48000:d=600")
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


@pytest.mark.parametrize("seconds", [0.01])  # mais curto que o atraso do filtro
def test_fast_method_with_a_short_sound(tmp_path, seconds):
    file = sound(tmp_path / "a.wav", source=f"sine=440:r=48000:d={seconds}")
    audio = logic.extract(file, tmp_path)
    assert samples(audio, logic.clean(audio, tmp_path, method="rapido")).size == RATE * seconds


# -- vídeo --
H264 = ("-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-c:a", "aac")
VP8 = ("-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus")
CODECS = {".mp4": H264, ".mov": H264, ".mkv": H264, ".ts": H264, ".webm": VP8}


def video(path: Path, *extra, video_delay: float = 0, sound_delay: float = 0) -> Path:
    codecs = CODECS[path.suffix]
    if codecs[1] not in encoders():
        pytest.skip(f"ffmpeg sem {codecs[1]}")
    ffmpeg(
        *("-itsoffset", video_delay, "-f", "lavfi", "-i", "testsrc2=s=160x120:r=25:d=3"),
        *("-itsoffset", sound_delay, "-f", "lavfi", "-i", click(2, 3)),
        *(*extra, *codecs, path),
    )
    return path


@dataclass(frozen=True)
class Content:
    """O que um arquivo tem, visto sem a ferramenta. Poucas chamadas: cada uma demora a abrir."""

    sound: dict
    duration: float
    tags: str
    click: float  # do estalo: desde o primeiro quadro do vídeo ou, sem vídeo, desde o começo
    picture: list[str]  # resumo de cada pacote de vídeo, sem recodificar nem descartar nada
    times: list[float]

    def same_picture(self, other: "Content") -> bool:
        times = pytest.approx(other.times, abs=0.0011)
        return bool(self.picture) and self.picture == other.picture and self.times == times


def look(path: Path) -> Content:
    command = [TOOLS.ffprobe, "-v", "error", "-of", "json", "-read_intervals", "%+#120"]
    command += ["-show_format", "-show_streams", "-show_entries", "frame=media_type,pts_time"]
    found = json.loads(subprocess.run([*command, path], check=True, capture_output=True).stdout)
    streams = found["streams"]
    [sound] = [stream for stream in streams if stream["codec_type"] == "audio"]
    outputs = ["-map", "0:a:0", "-ac", 1, "-ar", RATE, "-f", "f32le", "-"]
    seen, hashes = any(stream["codec_type"] == "video" for stream in streams), path.with_suffix("")
    if seen:
        outputs += ["-map", "0:V:0", "-c", "copy", "-copyinkf", "-f", "framemd5", hashes]
    raw = ffmpeg("-copyts", "-i", path, *outputs)
    click, rows, base = onset(np.frombuffer(raw, "<f4")) / RATE, [], 0.0
    if seen:
        first = {}
        for frame in found["frames"]:
            first.setdefault(frame["media_type"], float(frame["pts_time"]))
        click += first["audio"] - first["video"]
        text = hashes.read_text()
        hashes.unlink()
        base = 1 / int(re.search(r"#tb 0: 1/(\d+)", text)[1])
        # Entre os campos: 2 é o instante em que o quadro aparece e 5, o resumo do conteúdo.
        rows = [line.split(",") for line in text.splitlines() if not line.startswith("#")]
    return Content(
        sound,
        float(found["format"]["duration"]),
        str([found["format"].get("tags"), sound.get("tags")]),
        click,
        [row[5].strip() for row in rows],
        [(int(row[2]) - int(rows[0][2])) * base for row in rows],
    )


def compare(*paths: Path) -> list[Content]:
    with ThreadPoolExecutor() as pool:  # ao mesmo tempo: quase toda a demora é abrir programas
        return list(pool.map(look, paths))


def treat(file: Path, folder: Path, output: Path, strength: float = 100, **options):
    """Grava com o próprio original no lugar do tratado: o caminho dos arquivos é o mesmo."""
    audio = logic.extract(file, folder, **options)
    return logic.export(audio, audio.path, strength, output)


@pytest.mark.parametrize("delays", [(0, 0.476), (0.7, 0)], ids=["som-depois", "video-depois"])
@pytest.mark.parametrize("suffix", [".mp4", ".mkv", ".ts", ".webm"])
def test_sound_stays_in_sync_and_the_picture_is_the_same(tmp_path, suffix, delays):
    file = video(tmp_path / f"a{suffix}", video_delay=delays[0], sound_delay=delays[1])
    before, output = digest(file), tmp_path / f"b{suffix}"
    result = treat(file, tmp_path, output)
    old, new = compare(file, output)
    assert abs(new.click - old.click) <= 0.005
    assert new.same_picture(old)
    assert (new.sound["channels"], new.sound["sample_rate"]) == (2, str(RATE))
    assert abs(new.duration - old.duration) <= 0.05
    assert (result.path, result.duration, result.notes) == (output, new.duration, ())
    assert digest(file) == before


def test_video_that_begins_between_keyframes(tmp_path):
    whole = video(tmp_path / "a.ts", "-g", "50")
    data = whole.read_bytes()
    file = tmp_path / "meio.ts"  # como uma gravação de TV iniciada no meio
    file.write_bytes(data[len(data) // 188 // 4 * 188 :])
    output = tmp_path / "b.ts"
    treat(file, tmp_path, output)
    old, new = compare(file, output)
    assert new.same_picture(old) and abs(new.click - old.click) <= 0.005


def test_only_the_chosen_track_goes_out(tmp_path):
    file = tmp_path / "a.mkv"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=1", "-f", "lavfi", "-i", "sine=300:d=1"),
        *("-f", "lavfi", "-i", "sine=3000:d=1", "-map", "0", "-map", "1", "-map", "2"),
        *("-metadata:s:a:1", "language=por", *H264, file),
    )
    output = tmp_path / "b.mkv"
    result = treat(file, tmp_path, output, track=1)
    [stream] = media.probe(TOOLS, output).audios
    assert stream.language == "por" and "faixa de som 2" in result.notes[0]
    raw = ffmpeg("-i", output, "-ac", 1, "-ar", RATE, "-f", "f32le", "-")
    wave = np.frombuffer(raw, "<f4")[RATE // 4 : RATE * 3 // 4]
    assert np.argmax(np.abs(np.fft.rfft(wave))) * RATE / wave.size == pytest.approx(3000, abs=3)


@pytest.mark.parametrize("suffix, codec", [(".mov", "mov_text"), (".mkv", "srt")])
def test_subtitles_are_copied(tmp_path, suffix, codec):
    text = tmp_path / "a.srt"
    text.write_text("1\n00:00:01,000 --> 00:00:02,000\nOi\n")
    file = video(tmp_path / f"a{suffix}", "-i", text, "-c:s", codec)
    result = treat(file, tmp_path, tmp_path / f"b{suffix}")
    assert result.notes == ()
    lines = ffmpeg("-i", result.path, "-map", "0:s", "-f", "srt", "-").decode().split("\n")
    assert [line.strip() for line in lines[1:3]] == ["00:00:01,000 --> 00:00:02,000", "Oi"]


def test_subtitles_that_do_not_fit_are_left_out(tmp_path, monkeypatch):
    text = tmp_path / "a.srt"
    text.write_text("1\n00:00:01,000 --> 00:00:02,000\nOi\n")
    file = video(tmp_path / "a.mkv", "-i", text, "-c:s", "srt")
    real = media.run

    def run(tools, arguments, **options):
        if "0:s" in arguments:
            raise media.MediaError("não aceita legendas")
        return real(tools, arguments, **options)

    monkeypatch.setattr(media, "run", run)
    result = treat(file, tmp_path, tmp_path / "b.mkv")
    assert "legendas" in result.notes[0]
    assert "subtitle" not in [stream.kind for stream in media.probe(TOOLS, result.path).streams]


def test_the_original_is_never_the_destination(tmp_path):
    file = video(tmp_path / "a.mp4")
    before = digest(file)
    audio = logic.extract(file, tmp_path)
    with pytest.raises(logic.NoiseError, match="nunca é alterado"):
        logic.export(audio, audio.path, 100, file)
    with pytest.raises(logic.NoiseError, match="terminar em .mp4"):
        logic.export(audio, audio.path, 100, tmp_path / "b.avi")
    assert digest(file) == before


def test_other_containers_become_mkv(tmp_path):
    file = tmp_path / "a.avi"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=160x120:r=25:d=4", "-f", "lavfi", "-i", click()),
        *("-c:v", "mpeg4", "-c:a", "pcm_s16le", file),
    )
    assert logic.output_suffixes(media.probe(TOOLS, file)) == (".mkv",)
    output = tmp_path / "b.mkv"
    treat(file, tmp_path, output)
    old, new = compare(file, output)
    assert new.same_picture(old) and abs(new.click - old.click) <= 0.005


def test_sound_out_of_place_is_not_saved(tmp_path):
    """Um erro de verdade na remontagem é percebido, e o destino não aparece."""
    file = video(tmp_path / "a.ts", sound_delay=0.476)
    audio = logic.extract(file, tmp_path)
    wrong = replace(audio, stream=replace(audio.stream, start=audio.stream.start - 0.476))
    with pytest.MonkeyPatch.context() as patch:
        right = logic._check
        patch.setattr(logic, "_check", lambda _audio, saved: right(audio, saved))
        with pytest.raises(logic.NoiseError, match="sincronia"):
            with saving_to(tmp_path / "b.ts") as partial:
                logic.export(wrong, audio.path, 100, partial)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.ts", "original.f32"]


# -- áudio sem vídeo --
@pytest.mark.parametrize(
    "suffix, rate, codec",
    [
        (".mp3", 22_050, "mp3"),
        (".flac", 96_000, "flac"),
        (".m4a", 44_100, "aac"),
        (".ogg", 44_100, "vorbis"),
        (".opus", 48_000, "opus"),
    ],
)
def test_same_format_rate_and_duration(tmp_path, suffix, rate, codec):
    file = tmp_path / f"a{suffix}"
    extra = ("-c:a", "libvorbis") if suffix == ".ogg" else ()
    sound(file, "-metadata", "title=Teste", *extra, source=click(2, 3, rate))
    before, output = digest(file), tmp_path / f"b{suffix}"
    result = treat(file, tmp_path, output, 50)
    old, new = compare(file, output)
    found = (new.sound["codec_name"], new.sound["channels"], new.sound["sample_rate"])
    assert found == (codec, 2, str(rate))
    assert abs(new.duration - old.duration) <= 0.05 and abs(new.click - old.click) <= 0.005
    assert len(result.notes) == (rate > RATE)  # avisa que acima de 24 kHz nada é mantido
    assert "Teste" in new.tags
    assert digest(file) == before


def test_other_audio_formats_say_so(tmp_path):
    file = sound(tmp_path / "a.aiff")
    assert logic.output_suffixes(media.probe(TOOLS, file)) == (".wav", ".m4a")
    assert "WAV" in treat(file, tmp_path, tmp_path / "b.wav").notes[0]
    lossy = sound(tmp_path / "a.aac")
    assert logic.output_suffixes(media.probe(TOOLS, lossy)) == (".m4a", ".wav")


@pytest.mark.parametrize("output, layout", [("b.wav", "5.1(side)"), ("b.m4a", "5.1")])
def test_six_channels_stay_in_place(tmp_path, output, layout):
    tones = "|".join(f"sin({300 * n}*2*PI*t)/4" for n in range(1, 7))
    file = sound(tmp_path / "a.wav", source=f"aevalsrc='{tones}':s=48000:d=1:c=5.1(side)")
    treat(file, tmp_path, tmp_path / output)
    raw = ffmpeg("-i", tmp_path / output, "-f", "f32le", "-")
    wave = np.frombuffer(raw, "<f4").reshape(-1, 6)[RATE // 4 : RATE * 3 // 4]
    peaks = np.argmax(np.abs(np.fft.rfft(wave, axis=0)), axis=0) * 2
    # O quarto canal é o de graves, que o AAC limita a cerca de 120 Hz.
    assert [peak for n, peak in enumerate(peaks) if n != 3] == [300, 600, 900, 1500, 1800]
    command = [TOOLS.ffprobe, "-v", "error", "-show_entries", "stream=channel_layout"]
    command += ["-of", "csv=p=0", str(tmp_path / output)]
    assert subprocess.run(command, capture_output=True, text=True).stdout.strip() == layout
