"""Áudio e vídeo com o ffmpeg de verdade; sem ele na máquina, esses casos são pulados."""

import os
import subprocess
import threading
from pathlib import Path

import pytest

from featherbox_kit import programs

from .. import formats, logic, media
from .test_logic import run

FFMPEG = media.find_program("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg não instalado")


def media_file(path: Path, *, video: bool, audio: bool = True, seconds: float = 2) -> Path:
    command = [FFMPEG, "-loglevel", "error", "-y"]
    if video:
        command += ["-f", "lavfi", "-i", f"testsrc=size=641x361:rate=25:duration={seconds}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if video:
        command += ["-c:v", "ffv1"]
    if audio:
        command += ["-c:a", "pcm_s16le"]
    subprocess.run([*command, str(path)], check=True)
    return path


def streams(path: Path) -> list[str]:
    probe = media.find_program("ffprobe")
    result = subprocess.run(
        [probe, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip(", ") for line in result.stdout.split()]


@needs_ffmpeg
@pytest.mark.parametrize(
    "target,codec",
    [
        ("mp3", "mp3"),
        ("flac", "flac"),
        ("ogg", "vorbis"),
        ("opus", "opus"),
        ("m4a", "aac"),
        ("aac", "aac"),
    ],
)
def test_audio_formats(tmp_path, target, codec):
    source = media_file(tmp_path / "tom 100%.wav", video=False)
    outcome = run(tmp_path, [source], target)
    assert outcome.name == f"tom 100%.{target}"
    assert streams(outcome.path) == [codec]


@needs_ffmpeg
@pytest.mark.parametrize(
    "target,codecs",
    [
        ("mp4", ["h264", "aac"]),
        ("webm", ["vp9", "opus"]),
        ("avi", ["mpeg4", "mp3"]),
        ("mkv", ["h264", "aac"]),
        ("mov", ["h264", "aac"]),
        ("gif", ["gif"]),
        ("mp3", ["mp3"]),
        ("wav", ["pcm_s16le"]),
    ],
)
def test_video_formats(tmp_path, target, codecs):
    name = "v.avi" if target == "mkv" else "v.mkv"
    source = media_file(tmp_path / name, video=True, seconds=1)
    status = logic.Status()
    outcome = logic.run(logic.Job((source,), target), tmp_path / "w", status=status)
    assert streams(outcome.path) == codecs
    assert status.fraction == 1.0


@needs_ffmpeg
def test_video_compression_and_resize(tmp_path):
    source = media_file(tmp_path / "v.mkv", video=True)
    outcome = run(tmp_path, [source], "mp4", mode="compactar", quality="baixa", max_side=320)
    assert outcome.after < outcome.before
    probe = media.find_program("ffprobe")
    size = subprocess.run(
        [
            probe,
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=x",
            str(outcome.path),
        ],
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert size == "320x180"


@needs_ffmpeg
def test_media_errors(tmp_path):
    silent = media_file(tmp_path / "mudo.mkv", video=True, audio=False, seconds=1)
    with pytest.raises(logic.ConversionError, match="faixa"):
        run(tmp_path, [silent], "mp3")
    broken = tmp_path / "q.mp4"
    broken.write_bytes(b"nada" * 100)
    with pytest.raises(logic.ConversionError, match="corrompido"):
        run(tmp_path, [broken], "mp3")
    playlist = tmp_path / "lista.mp4"
    playlist.write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/a.ts\n#EXT-X-ENDLIST\n")
    with pytest.raises(logic.ConversionError):
        run(tmp_path, [playlist], "mp3")


TONE = ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
PICTURE = ["-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=1"]


def generate(path: Path, *arguments) -> Path:
    command = [FFMPEG, "-nostdin", "-loglevel", "error", "-y", *map(str, arguments), str(path)]
    subprocess.run(command, check=True)
    return path


# Cada extensão aceita, com o que se grava de costume nela.
RECORDED = {
    "mp3": "-c:a libmp3lame",
    "wav": "",
    "flac": "",
    "ogg": "-c:a libvorbis",
    "opus": "-c:a libopus",
    "m4a": "-c:a aac",
    "aac": "-c:a aac",
    "wma": "-c:a wmav2",
    "aiff": "",
    "amr": "-c:a libopencore_amrnb -ar 8000 -ac 1 -b:a 12.2k",
    "mp4": "-c:v mpeg4",
    "mkv": "-c:v mpeg4",
    "webm": "-c:v libvpx",
    "avi": "-c:v mpeg4",
    "mov": "-c:v mpeg4",
    "wmv": "-c:v wmv2",
    "flv": "-c:v flv1 -ar 44100",
    "m4v": "-c:v mpeg4 -f mp4",
    "mpg": "-c:v mpeg1video",
    "mpeg": "-c:v mpeg2video -f vob",
    "ts": "-c:v mpeg2video",
    "3gp": "-c:v mpeg4 -c:a aac",
}
# Variantes menos comuns com as mesmas extensões: outro contêiner ou a faixa sem contêiner.
VARIANTS = [
    ("wav", "-f w64"),
    ("wav", "-rf64 always"),
    ("flac", "-c:a flac -f ogg"),
    ("m4a", "-c:a alac"),
    ("aac", "-c:a aac -f latm"),
    ("aiff", "-f caf"),
    ("amr", "-c:a libvo_amrwbenc -ar 16000 -ac 1"),
    ("m4v", "-c:v mpeg4 -an -f m4v"),
    ("mp4", "-c:v libx264 -an -f h264"),
    ("mp4", "-c:v libx265 -x265-params log-level=none -an -f hevc"),
    ("mpg", "-c:v mpeg1video -an -f mpeg1video"),
    ("mpg", "-c:v mpeg2video -an -f mpeg2video"),
    ("ts", "-c:v mpeg2video -mpegts_m2ts_mode 1 -f mpegts"),
]


def test_every_media_extension_is_tested():
    assert set(RECORDED) == {*formats.INPUTS[formats.AUDIO], *formats.INPUTS[formats.VIDEO]}


@needs_ffmpeg
@pytest.mark.parametrize("ext,options", [*RECORDED.items(), *VARIANTS])
def test_every_input_format_is_read(tmp_path, ext, options):
    video = ext in formats.INPUTS[formats.VIDEO]
    inputs = [*PICTURE, *TONE] if video else TONE
    source = generate(tmp_path / f"original.{ext}", *inputs, *options.split())
    target = "avi" if video and ext != "avi" else "mkv" if video else "opus"
    if ext == "opus":
        target = "wav"
    assert streams(run(tmp_path, [source], target).path)


def disguised_list(folder: Path, kind: str) -> Path:
    """Texto com nome de vídeo que aponta para outra mídia, também gerada aqui."""
    generate(folder / "outro.m4a", *TONE, "-c:a", "aac")
    generate(folder / "outro.ts", *TONE, "-c:a", "aac")
    address = (folder / "outro.m4a").as_posix()  # o endereço relativo não funciona no Windows
    text = {
        "ffconcat": "ffconcat version 1.0\nfile outro.ts\nduration 1\n",
        "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\noutro.ts\n#EXT-X-ENDLIST\n",
        "dash": '<?xml version="1.0"?>\n<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
        'mediaPresentationDuration="PT1S" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011">'
        '<Period><AdaptationSet mimeType="audio/mp4">'
        f'<Representation id="0" bandwidth="1000"><BaseURL>{address}</BaseURL></Representation>'
        "</AdaptationSet></Period></MPD>",
    }
    path = folder / "video.mp4"
    path.write_text(text[kind], "utf-8", newline="\n")
    return path


@needs_ffmpeg
@pytest.mark.parametrize("kind", ["ffconcat", "hls", "dash"])
def test_input_never_opens_another_file(tmp_path, kind):
    source = disguised_list(tmp_path, kind)
    assert media.duration(FFMPEG, source) == 0
    with pytest.raises(logic.ConversionError, match="corrompido"):
        run(tmp_path, [source], "mp3")
    assert not list(tmp_path.rglob("*.mp3"))


@needs_ffmpeg
def test_media_cancel_kills_ffmpeg(tmp_path, monkeypatch):
    source = media_file(tmp_path / "v.mkv", video=True, seconds=20)
    opened = []
    popen = programs.subprocess.Popen

    def record(command, **options):
        opened.append(popen(command, **options))
        return opened[-1]

    monkeypatch.setattr(programs.subprocess, "Popen", record)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    workdir = tmp_path / "w"
    with pytest.raises(logic.Cancelled, match="^Conversão cancelada.$"):
        logic.run(logic.Job((source,), "webm", quality="alta"), workdir, cancel=cancel)
    assert opened and all(process.poll() is not None for process in opened)
    for file in workdir.rglob("*.webm"):
        file.unlink()  # falharia se o ffmpeg continuasse com o arquivo aberto


@needs_ffmpeg
def test_progress_grows_until_the_end(tmp_path):
    source = media_file(tmp_path / "v.mkv", video=True, seconds=8)
    steps = []
    media.run(
        FFMPEG, source, tmp_path / "s.webm", "webm", "alta", 0, threading.Event(), steps.append
    )
    assert steps == sorted(steps) and steps[-1] == 1.0
    assert any(0 < step < 1 for step in steps)


def fake_result(monkeypatch, stderr: str, returncode: int = 1):
    """Troca a execução por uma resposta pronta; a duração fica em 10 s."""

    def run_program(args, *, on_line=None, **options):
        if on_line is None:
            return programs.ProgramResult(0, b"10.0\r\n", "")
        for line in filter(str.strip, stderr.splitlines()):
            on_line(line)
        return programs.ProgramResult(returncode, b"", stderr)

    monkeypatch.setattr(media, "run_program", run_program)
    monkeypatch.setattr(media, "find_program", lambda name, env=None: f"C:/{name}.exe")


def test_progress_lines_are_not_the_error(tmp_path, monkeypatch):
    stderr = (
        "frame=10\nfps=0.00\nstream_0_0_q=28.0\nout_time_us=5000000\nout_time=00:00:05.0\n"
        "speed=   2x\nprogress=continue\nfalha=estranha do codificador\n"
        "out_time_us=N/A\nbitrate=N/A\nprogress=end\n"
    )
    fake_result(monkeypatch, stderr)
    steps = []
    with pytest.raises(logic.ConversionError, match="falhou: falha=estranha do codificador$"):
        media.run(
            "C:/ffmpeg.exe",
            tmp_path / "a.mp4",
            tmp_path / "s.mp3",
            "mp3",
            "media",
            0,
            threading.Event(),
            steps.append,
        )
    assert steps == [0.5]


windows_only = pytest.mark.skipif(os.name != "nt", reason=".cmd só existe no Windows")


def batch_file(folder: Path, name: str) -> Path:
    """Um .cmd que deixa um rastro se for executado."""
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.cmd").write_text('@echo executado > "%~dp0rastro.txt"\r\n', "ascii")
    return folder


@windows_only
def test_batch_shortcut_is_refused_without_running(tmp_path, monkeypatch):
    folder = batch_file(tmp_path / "atalhos", "ffmpeg")
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "a.mp3"
    source.write_bytes(b"x")
    with pytest.raises(logic.ConversionError, match=r"(?i)ffmpeg\.cmd é um script.*winget"):
        run(tmp_path, [source], "wav")
    assert not (folder / "rastro.txt").exists()


@windows_only
def test_ffprobe_shortcut_is_refused_without_running(tmp_path, monkeypatch):
    folder = batch_file(tmp_path / "atalhos", "ffprobe")
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(logic.ConversionError, match=r"(?i)ffprobe\.cmd é um script"):
        media.duration(str(tmp_path / "ffmpeg.exe"), tmp_path / "a.mp3")
    assert not (folder / "rastro.txt").exists()


@windows_only
def test_executable_is_preferred_to_the_shortcut(tmp_path, monkeypatch):
    shortcuts = batch_file(tmp_path / "atalhos", "ffmpeg")
    real = tmp_path / "real"
    real.mkdir()
    (real / "ffmpeg.exe").write_bytes(b"x")  # nunca é executado
    monkeypatch.setenv("PATH", os.pathsep.join((str(shortcuts), str(real))))
    assert Path(media.find_program("ffmpeg")) == real / "ffmpeg.exe"


def test_missing_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "find_program", lambda *a: None)
    source = tmp_path / "a.mp3"
    source.write_bytes(b"x")
    with pytest.raises(logic.ConversionError, match="winget"):
        run(tmp_path, [source], "wav")


def test_find_program_ignores_current_folder(tmp_path, monkeypatch):
    (tmp_path / "ffmpeg.exe").write_bytes(b"x")  # nunca é executado
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert media.find_program("ffmpeg", {"PATH": str(empty)}) is None
    assert media.find_program("ffmpeg", {"PATH": "."}) is None
