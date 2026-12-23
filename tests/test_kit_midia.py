"""Áudio e vídeo pelo kit, com o ffmpeg de verdade e mídia curta gerada na hora."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import media
from featherbox_kit.programs import find_program

HAS_FFMPEG = bool(find_program("ffmpeg") and find_program("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg não instalado")
EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture
def tools():
    return media.find_tools()


def ffmpeg(*args: object) -> None:
    program = find_program("ffmpeg")
    command = [program, "-nostdin", "-loglevel", "error", "-y", *map(str, args)]
    subprocess.run(command, check=True, timeout=60)


def picture(seconds: float = 1, size: str = "320x180") -> list[str]:
    return ["-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={seconds}"]


def tone(seconds: float = 1) -> list[str]:
    return ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]


@pytest.fixture
def clip(tmp_path) -> Path:
    """Um segundo de vídeo com som; quadro-chave a cada 10 quadros."""
    path = tmp_path / "original.mp4"
    codecs = ["-c:v", "mpeg4", "-g", "10", "-c:a", "aac", "-ac", "2"]
    ffmpeg(*picture(), *tone(), *codecs, "-metadata:s:a:0", "language=por", path)
    return path


# -- programas ----------------------------------------------------------------
@pytest.fixture
def install(tmp_path, monkeypatch):
    """Cria programas de mentira; só as pastas deles ficam no PATH."""
    folders: list[str] = []
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "vazio"))
    monkeypatch.setenv("PATH", "")

    def create(folder: str, *names: str) -> Path:
        path = tmp_path / folder
        path.mkdir(exist_ok=True)
        for name in names:
            (path / name).touch(mode=0o755)
        if str(path) not in folders:
            folders.append(str(path))
        monkeypatch.setenv("PATH", os.pathsep.join(folders))
        return path

    return create


def test_prefers_the_ffprobe_beside_ffmpeg(install):
    install("antigo", f"ffprobe{EXE}")
    folder = install("novo", f"ffmpeg{EXE}", f"ffprobe{EXE}")
    assert Path(media.find_tools().ffprobe).parent == folder


def test_finds_ffprobe_in_another_folder(install):
    install("um", f"ffmpeg{EXE}")
    folder = install("dois", f"ffprobe{EXE}")
    assert Path(media.find_tools().ffprobe).parent == folder


@pytest.mark.parametrize(
    "names",
    [
        (),
        (f"ffmpeg{EXE}",),
        (f"ffprobe{EXE}",),
        pytest.param(
            ("ffmpeg.cmd", "ffprobe.cmd"),
            marks=pytest.mark.skipif(os.name != "nt", reason="scripts .cmd são do Windows"),
        ),
    ],
)
def test_missing_program_says_how_to_install(install, names):
    install("pasta", *names)
    with pytest.raises(media.MediaError, match=media.INSTALL_FFMPEG):
        media.find_tools()


@needs_ffmpeg
def test_has_filter(tools):
    assert media.has_filter(tools, "scale")
    assert not media.has_filter(tools, "filtro_que_nao_existe")


# -- informações --------------------------------------------------------------
@needs_ffmpeg
def test_probe_describes_file_and_streams(tools, clip):
    info = media.probe(tools, clip)
    assert info.path == clip.resolve()
    assert "mp4" in info.container.split(",")
    assert info.duration == pytest.approx(1, abs=0.1)
    assert info.size == clip.stat().st_size
    video, audio = info.streams
    assert info.video is video and info.audios == (audio,)
    assert (video.index, video.kind, video.codec) == (0, "video", "mpeg4")
    assert (video.width, video.height, video.rotation) == (320, 180, 0)
    assert (video.pix_fmt, video.hdr, video.attached_pic) == ("yuv420p", False, False)
    assert (audio.kind, audio.codec, audio.channels) == ("audio", "aac", 2)
    assert (audio.sample_rate, audio.language) == (48000, "por")


@needs_ffmpeg
def test_probe_reads_when_each_stream_starts(tools, tmp_path):
    path = tmp_path / "atraso.mkv"
    ffmpeg(*picture(), "-itsoffset", "0.5", *tone(), "-c:v", "mpeg4", "-c:a", "pcm_s16le", path)
    info = media.probe(tools, path)
    assert info.audios[0].start - info.video.start == pytest.approx(0.5, abs=0.05)


@needs_ffmpeg
@pytest.mark.parametrize("turn", [90, -90])
def test_rotated_video_has_the_size_seen_on_screen(tools, clip, tmp_path, turn):
    path = tmp_path / "celular.mp4"
    ffmpeg("-display_rotation", turn, "-i", clip, "-c", "copy", path)
    video = media.probe(tools, path).video
    assert (video.width, video.height, video.rotation) == (180, 320, turn % 360)


@needs_ffmpeg
def test_cover_is_not_video(tools, tmp_path):
    path = tmp_path / "musica.mp3"
    cover = ["-map", "1:a", "-map", "0:v", "-frames:v", "1", "-c:v", "png"]
    ffmpeg(*picture(), *tone(), *cover, "-disposition:v", "attached_pic", path)
    info = media.probe(tools, path)
    assert [s.attached_pic for s in info.streams if s.kind == "video"] == [True]
    assert info.video is None and len(info.audios) == 1


NAMES = [
    "-i.mp4",
    "-y",
    "férias à praia, nº 1.mp4",
    "d'água  'x'.mp4",
    "100% [a] #1 %03d & $(b);.mp4",
]
if os.name != "nt":
    NAMES.append('aspas "duplas".mp4')


@needs_ffmpeg
@pytest.mark.parametrize("name", NAMES)
def test_any_file_name_is_only_a_name(tools, clip, tmp_path, monkeypatch, name):
    clip.rename(tmp_path / name)
    monkeypatch.chdir(tmp_path)
    assert media.probe(tools, Path(name)).video


# -- pacotes ------------------------------------------------------------------
@needs_ffmpeg
@pytest.mark.parametrize("kind", ["mp4", "ts", "mkv"])
def test_packets_have_times_and_key_frames(tools, clip, tmp_path, kind):
    path = tmp_path / f"copia.{kind}"
    ffmpeg("-i", clip, "-c", "copy", path)
    info = media.probe(tools, path)
    found = media.packets(tools, path, info.video)
    assert len(found) == 25
    keys = [time - info.video.start for time, flags in found if "K" in flags]
    assert keys == pytest.approx([0, 0.4, 0.8], abs=0.01)
    assert len(media.packets(tools, path, info.audios[0])) > 40


@needs_ffmpeg
def test_packets_without_time_are_none(tools, tmp_path):
    path = tmp_path / "antigo.avi"
    ffmpeg(*picture(), "-c:v", "mpeg4", "-bf", "2", path)
    found = media.packets(tools, path, media.probe(tools, path).video)
    assert len(found) >= 25 and None in {time for time, _ in found}


@needs_ffmpeg
def test_too_many_packets_are_refused(tools, clip, monkeypatch):
    video = media.probe(tools, clip).video
    monkeypatch.setattr(media, "MAX_PACKETS", 25)
    assert len(media.packets(tools, clip, video)) == 25
    monkeypatch.setattr(media, "MAX_PACKETS", 24)
    with pytest.raises(media.MediaError, match="pacotes demais"):
        media.packets(tools, clip, video)


@needs_ffmpeg
def test_packets_do_not_follow_a_disguised_list(tools, clip, disguised):
    with pytest.raises(media.MediaError, match="aceito"):
        media.packets(tools, disguised, media.probe(tools, clip).video)


# -- entrada hostil -----------------------------------------------------------
@pytest.fixture(params=["ffconcat", "hls"])
def disguised(request, tmp_path) -> Path:
    """Lista com nome de vídeo que aponta para outro arquivo do disco."""
    ffmpeg(*tone(), "-c:a", "aac", tmp_path / "segredo.ts")
    text = {
        "ffconcat": "ffconcat version 1.0\nfile segredo.ts\n",
        "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nsegredo.ts\n#EXT-X-ENDLIST\n",
    }
    path = tmp_path / "video.mp4"
    path.write_text(text[request.param], "utf-8", newline="\n")
    return path


@needs_ffmpeg
def test_disguised_list_is_refused(tools, disguised):
    with pytest.raises(media.MediaError, match="não é um áudio ou vídeo aceito"):
        media.probe(tools, disguised)


@needs_ffmpeg
@pytest.mark.parametrize("disguised", ["ffconcat"], indirect=True)
def test_protocol_limit_alone_would_open_the_other_file(tools, disguised):
    """Prova de que o limite de formatos é necessário: sem ele, a lista é seguida."""
    args = [tools.ffprobe, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0"]
    limits = {"protocolo": ["-protocol_whitelist", "file,pipe"], "os dois": list(media._SAFE)}
    seen = {
        name: subprocess.run([*args, *limit, "-i", disguised], capture_output=True).stdout.strip()
        for name, limit in limits.items()
    }
    assert seen == {"protocolo": b"aac", "os dois": b""}


@needs_ffmpeg
@pytest.mark.parametrize("content", [b"apenas um texto\n" * 50, b"\x00" * 5000])
def test_other_content_is_refused(tools, tmp_path, content):
    path = tmp_path / "nome secreto.mp4"
    path.write_bytes(content)
    with pytest.raises(media.MediaError, match="corrompido") as error:
        media.probe(tools, path)
    assert "secreto" not in str(error.value)


def test_missing_empty_and_folder_have_their_own_messages(tmp_path):
    tools = media.Tools("ffmpeg", "ffprobe")
    (tmp_path / "vazio.mp4").touch()
    for name, message in {"nada.mp4": "encontrado", "vazio.mp4": "vazio", ".": "pasta"}.items():
        with pytest.raises(media.MediaError, match=message):
            media.probe(tools, tmp_path / name)


@pytest.fixture
def answer(monkeypatch, tmp_path):
    """probe() de um arquivo qualquer, com a resposta do ffprobe escolhida pelo teste."""
    path = tmp_path / "a.mp4"
    path.write_bytes(b"x")

    def ask(streams: list[dict], **details) -> media.Info:
        reply = json.dumps({"streams": streams, "format": details}).encode()
        done = SimpleNamespace(returncode=0, stdout=reply, stderr="")
        monkeypatch.setattr(media, "run_program", lambda *args, **options: done)
        return media.probe(media.Tools("ffmpeg", "ffprobe"), path)

    return ask


@pytest.mark.parametrize("duration", [None, "N/A", "-1", "0", "inf", "nan", "86401", "1e400"])
def test_impossible_duration_is_refused(answer, duration):
    with pytest.raises(media.MediaError, match="duração|24 horas"):
        answer([{"codec_type": "audio"}], duration=duration)


def test_too_many_streams_are_refused(answer):
    assert len(answer([{}] * media.MAX_STREAMS, duration="1").streams) == media.MAX_STREAMS
    with pytest.raises(media.MediaError, match="65 faixas"):
        answer([{}] * (media.MAX_STREAMS + 1), duration="1")


def test_absurd_values_become_zero_or_empty(answer):
    track = {
        "codec_type": "video",
        "width": -5,
        "height": "inf",
        "start_time": "N/A",
        "tags": {"language": "<b>\n"},
        "side_data_list": [{}, {"rotation": "nan"}],
    }
    video = answer([track], duration="1").video
    assert (video.width, video.height, video.start, video.rotation) == (0, 0, 0.0, 0)
    assert video.language == ""


@pytest.mark.parametrize(
    "transfer,hdr", [("smpte2084", True), ("arib-std-b67", True), ("bt709", False)]
)
def test_hdr_comes_from_the_transfer_curve(answer, transfer, hdr):
    video = answer([{"codec_type": "video", "color_transfer": transfer}], duration="1").video
    assert video.hdr is hdr
