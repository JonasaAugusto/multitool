"""Áudio e vídeo pelo kit, com o ffmpeg de verdade e mídia curta gerada na hora."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import media, programs
from featherbox_kit.files import saving_to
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
@pytest.fixture(params=["ffconcat", "hls", "dash"])
def disguised(request, tmp_path) -> Path:
    """Lista com nome de vídeo que aponta para outro arquivo do disco."""
    ffmpeg(*tone(), "-c:a", "aac", tmp_path / "segredo.ts")
    ffmpeg(*tone(), "-c:a", "aac", tmp_path / "segredo.m4a")
    address = (tmp_path / "segredo.m4a").as_posix()
    text = {
        "ffconcat": "ffconcat version 1.0\nfile segredo.ts\n",
        "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nsegredo.ts\n#EXT-X-ENDLIST\n",
        "dash": '<?xml version="1.0"?>\n<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
        'mediaPresentationDuration="PT1S" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011">'
        '<Period><AdaptationSet mimeType="audio/mp4"><Representation id="0" bandwidth="1000">'
        f"<BaseURL>{address}</BaseURL></Representation></AdaptationSet></Period></MPD>",
    }
    path = tmp_path / "video.mp4"
    path.write_text(text[request.param], "utf-8", newline="\n")
    return path


@needs_ffmpeg
def test_disguised_list_is_refused(tools, disguised):
    with pytest.raises(media.MediaError, match="não é um áudio ou vídeo aceito"):
        media.probe(tools, disguised)


@needs_ffmpeg
@pytest.mark.parametrize("disguised", ["ffconcat", "dash"], indirect=True)
def test_protocol_limit_alone_would_open_the_other_file(tools, disguised):
    """Prova de que o limite de formatos é necessário: sem ele, a lista é seguida."""
    args = [tools.ffprobe, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0"]
    limits = {"protocolo": ["-protocol_whitelist", "file,pipe"], "os dois": media.INPUT_LIMITS}
    seen = {
        name: subprocess.run([*args, *limit, "-i", disguised], capture_output=True).stdout.strip()
        for name, limit in limits.items()
    }
    assert b"aac" in seen["protocolo"] and seen["os dois"] == b""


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


# -- execução -----------------------------------------------------------------
SLOW = ["-re", *picture(30)]  # no ritmo da reprodução: há tempo de sobra para cancelar


@pytest.fixture
def started(monkeypatch):
    """Processos abertos pelo kit durante o teste; ao fim, nenhum pode continuar rodando."""
    processes = []
    original = subprocess.Popen

    def spy(*args, **options):
        processes.append(original(*args, **options))
        return processes[-1]

    monkeypatch.setattr(programs.subprocess, "Popen", spy)
    yield processes
    alive = [process for process in processes if process.poll() is None]
    for process in alive:
        process.kill()
    assert not alive


@needs_ffmpeg
@pytest.mark.parametrize("name", NAMES)
def test_run_converts_files_with_any_name(tools, clip, tmp_path, monkeypatch, name):
    clip.rename(tmp_path / name)
    monkeypatch.chdir(tmp_path)
    target = tmp_path / f"-saída {name}.mkv"
    with saving_to(target) as partial:
        media.run(tools, [*media.input_arguments(Path(name)), "-c", "copy", str(partial)])
    assert media.probe(tools, target).video
    assert not list(tmp_path.glob(".parcial-*"))


@needs_ffmpeg
def test_input_options_come_before_the_input(tools, clip, tmp_path):
    target = tmp_path / "fim.wav"
    media.run(tools, [*media.input_arguments(clip, "-ss", "0.5"), "-vn", str(target)])
    assert media.probe(tools, target).duration == pytest.approx(0.5, abs=0.06)


@needs_ffmpeg
def test_progress_only_grows_and_ends_in_one(tools, tmp_path):
    seen: list[float] = []
    args = ["-re", *picture(2), "-c:v", "mpeg4", str(tmp_path / "a.mp4")]
    log = media.run(tools, args, total=2, on_progress=seen.append)
    assert len(seen) > 2 and seen[-1] == 1.0
    assert all(before < after for before, after in zip(seen, seen[1:], strict=False))
    assert log == ""


@needs_ffmpeg
def test_cancel_ends_ffmpeg_and_leaves_no_file(tools, tmp_path, started):
    cancel = threading.Event()
    target = tmp_path / "saída.mkv"
    seen = []

    def stop(_: float) -> None:
        seen.extend(tmp_path.iterdir())
        cancel.set()

    begin = time.monotonic()
    with pytest.raises(media.MediaCancelled), saving_to(target) as partial:
        args = [*SLOW, "-c:v", "mpeg4", str(partial)]
        media.run(tools, args, total=30, on_progress=stop, cancel=cancel)
    assert time.monotonic() - begin < 15
    assert seen  # o parcial existia
    assert started[0].poll() is not None
    assert list(tmp_path.iterdir()) == []


@needs_ffmpeg
def test_ffmpeg_killed_midway_is_an_error_without_final_file(tools, tmp_path, started):
    target = tmp_path / "saída.mkv"
    with pytest.raises(media.MediaError, match="não conseguiu"), saving_to(target) as partial:
        args = [*SLOW, "-c:v", "mpeg4", str(partial)]
        media.run(tools, args, total=30, on_progress=lambda _: started[0].kill())
    assert list(tmp_path.iterdir()) == []


@needs_ffmpeg
def test_failure_in_the_progress_callback_ends_ffmpeg(tools, started):
    def fail(_: float) -> None:
        raise RuntimeError("tela fechada")

    with pytest.raises(RuntimeError):
        media.run(tools, [*SLOW, "-f", "null", "-"], total=30, on_progress=fail)
    assert started[0].poll() is not None


# Programa que usa o kit e avisa o número do processo do ffmpeg quando o trabalho começa.
APP = """
import subprocess, sys
from featherbox_kit import media
opened = []
original = subprocess.Popen
def spy(*args, **options):
    opened.append(original(*args, **options))
    return opened[-1]
subprocess.Popen = spy
tell = lambda _: print(opened[0].pid, flush=True)
media.run(media.find_tools(), sys.argv[1:], total=30, on_progress=tell)
"""


@needs_ffmpeg
@pytest.mark.skipif(os.name != "nt", reason="a proteção usa um recurso do Windows")
def test_ffmpeg_does_not_outlive_a_crashed_app(tmp_path):
    root = Path(media.__file__).parents[1]
    target = tmp_path / "saída.mkv"
    command = [sys.executable, "-c", APP, *SLOW, "-c:v", "mpeg4", str(target)]
    with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE) as app:
        pid = int(app.stdout.readline())
        running = {number: name for number, _, name in media._processes()}
        app.kill()
    assert running[pid].lower().startswith("ffmpeg")
    limit = time.monotonic() + 5
    while (alive := pid in {n for n, _, _ in media._processes()}) and time.monotonic() < limit:
        time.sleep(0.1)
    if alive:
        os.kill(pid, 9)
    assert not alive


@needs_ffmpeg
def test_run_does_not_follow_a_disguised_list(tools, tmp_path, disguised):
    target = tmp_path / "copia.wav"
    with pytest.raises(media.MediaError, match="aceito"):
        media.run(tools, [*media.input_arguments(disguised), str(target)])
    assert not target.exists()


@needs_ffmpeg
@pytest.mark.parametrize(
    "options,message",
    [
        (["-map", "0:s:0"], "não tem a faixa"),
        (["-c:v", "codificador_inventado"], "não tem o codificador"),
        (["-vf", "filtro_inventado"], "não conseguiu processar"),
        (["-f", "formato_inventado"], "não conseguiu processar"),
    ],
)
def test_errors_are_short_and_have_no_path(tools, clip, tmp_path, options, message):
    source = clip.rename(tmp_path / "nome secreto.mp4")
    target = tmp_path / "destino secreto.mp4"
    with pytest.raises(media.MediaError, match=message) as error:
        media.run(tools, [*media.input_arguments(source), *options, str(target)])
    text = str(error.value)
    assert "secreto" not in text and tmp_path.name not in text and len(text) < 300


@pytest.mark.parametrize(
    "line,detail",
    [
        ("[mp4 @ 000001a2] Algo falhou", "Algo falhou"),
        ("Falha em {path}: motivo", "Falha em arquivo: motivo"),
        ("Falha em {name}", ""),
        (r"Falha em C:\\Users\\fulano\\outro.srt", ""),
        ("Falha em /home/fulano/outro.srt", ""),
    ],
)
def test_detail_never_has_a_path(tmp_path, line, detail):
    path = tmp_path / "secreto.mp4"
    line = line.replace("{path}", str(path)).replace("{name}", path.name)
    assert media._without_paths(line, ["-i", str(path)]) == detail


def test_full_disk_has_its_own_message():
    assert "espaço" in media._explain("av_interleaved_write_frame(): No space left on device", [])


@pytest.fixture
def messages(monkeypatch):
    """Faz o ffmpeg "escrever" as linhas escolhidas pelo teste."""

    def write(lines):
        def fake(args, *, on_line, **options):
            for line in lines:
                on_line(line)
            return SimpleNamespace(returncode=0, stdout=b"", stderr="")

        monkeypatch.setattr(media, "run_program", fake)
        return media.run(media.Tools("ffmpeg", "ffprobe"), [])

    return write


def test_log_keeps_only_the_last_megabyte(messages):
    log = messages(f"linha {number:06} " + "x" * 200 for number in range(10_000))
    assert 990_000 < len(log) <= media.MAX_LOG
    assert "linha 009999" in log and "linha 000000" not in log
    assert len(messages(["y" * 3_000_000])) == media.MAX_LOG


def test_endless_messages_stop_the_work(messages, monkeypatch):
    monkeypatch.setattr(media, "MAX_MESSAGES", 10_000)
    with pytest.raises(media.MediaError, match="erros demais"):
        messages("erro" * 10 for _ in range(1000))


@needs_ffmpeg
def test_verbose_log_has_what_filters_report(tools, clip):
    args = [*media.input_arguments(clip), "-vn", "-af", "volumedetect", "-f", "null", "-"]
    log = media.run(tools, args, verbose=True)
    assert "mean_volume" in log and "out_time" not in log
    assert "mean_volume" not in media.run(tools, args)


# -- prévia -------------------------------------------------------------------
def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82")
    return int.from_bytes(data[16:20]), int.from_bytes(data[20:24])


@needs_ffmpeg
def test_frame_is_a_png_no_larger_than_asked(tools, clip, tmp_path):
    assert png_size(media.frame(tools, clip, 0)) == (320, 180)  # nunca amplia
    assert png_size(media.frame(tools, clip, 0.5, max_side=100)) == (100, 56)
    ffmpeg("-display_rotation", 90, "-i", clip, "-c", "copy", tmp_path / "em pé.mp4")
    assert png_size(media.frame(tools, tmp_path / "em pé.mp4", 0, max_side=160)) == (90, 160)


@needs_ffmpeg
def test_frame_is_the_one_at_the_asked_time(tools, tmp_path):
    """Preto no primeiro segundo e branco no segundo, num arquivo que não começa em zero."""
    path = tmp_path / "duas cores.ts"
    colors = "color=black:s=64x64:d=1[a];color=white:s=64x64:d=1[b];[a][b]concat"
    ffmpeg("-filter_complex", colors, "-c:v", "mpeg2video", "-g", "5", path)
    level = []
    for seconds in (0.9, 1.1):
        image = tmp_path / f"{seconds}.png"
        image.write_bytes(media.frame(tools, path, seconds))
        gray = ["-vf", "scale=1:1,format=gray", "-f", "rawvideo", tmp_path / "ponto"]
        ffmpeg("-i", image, *gray)
        level.append((tmp_path / "ponto").read_bytes()[0])
    assert level[0] < 30 and level[1] > 220


@needs_ffmpeg
def test_frame_applies_filters_before_shrinking(tools, clip):
    assert png_size(media.frame(tools, clip, 0, filters="crop=100:180", max_side=90)) == (50, 90)


@needs_ffmpeg
@pytest.mark.parametrize("seconds", [5, -1, float("nan"), float("inf")])
def test_frame_outside_the_video_is_refused(tools, clip, seconds):
    with pytest.raises(media.MediaError, match="instante"):
        media.frame(tools, clip, seconds)


@needs_ffmpeg
def test_frame_refuses_sound_and_disguised_list(tools, tmp_path, disguised):
    ffmpeg(*tone(), tmp_path / "som.wav")
    with pytest.raises(media.MediaError, match="não tem a faixa"):
        media.frame(tools, tmp_path / "som.wav", 0)
    with pytest.raises(media.MediaError, match="aceito"):
        media.frame(tools, disguised, 0)


@needs_ffmpeg
def test_frame_can_be_cancelled(tools, clip, started):
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    with pytest.raises(media.MediaCancelled):  # o filtro repete o quadro por horas
        media.frame(tools, clip, 0, cancel, filters="loop=-1:1,trim=start=99999")
    assert started[0].poll() is not None


# -- tempo em texto -----------------------------------------------------------
@pytest.mark.parametrize(
    "text,seconds",
    [
        ("83", 83),
        ("1:23", 83),
        ("01:02:03,5", 3723.5),
        ("01:02:03.500", 3723.5),
        (" 0,25 ", 0.25),
        ("90:00", 5400),
    ],
)
def test_parse_time(text, seconds):
    assert media.parse_time(text) == pytest.approx(seconds)


@pytest.mark.parametrize(
    "text",
    ["", "1:99", "1:60:00", "-5", "abc", "1:2:3:4", "1e3", "nan", "5,", ":30", "١٢", "9" * 5000],
)
def test_parse_time_refuses(text):
    with pytest.raises(media.MediaError, match="Tempo inválido"):
        media.parse_time(text)


@pytest.mark.parametrize(
    "seconds,text",
    [
        (0, "00:00:00,000"),
        (62.345, "00:01:02,345"),
        (59.9996, "00:01:00,000"),
        (86400, "24:00:00,000"),
    ],
)
def test_format_time_is_read_back(seconds, text):
    assert media.format_time(seconds) == text
    assert media.parse_time(text) == pytest.approx(seconds, abs=0.001)


@pytest.mark.parametrize("seconds", [-0.5, float("nan"), float("inf")])
def test_format_time_refuses(seconds):
    with pytest.raises(ValueError):
        media.format_time(seconds)


# -- espaço -------------------------------------------------------------------
def test_check_space_keeps_a_margin(tmp_path, monkeypatch):
    usage = SimpleNamespace(free=1_500_000_000)
    monkeypatch.setattr(media.shutil, "disk_usage", lambda folder: usage)
    media.check_space(tmp_path, 1_300_000_000)
    with pytest.raises(media.MediaError, match="cerca de 1,6 GB e há 1,5 GB livres"):
        media.check_space(tmp_path, 1_400_000_000)


def test_check_space_of_a_missing_folder(tmp_path):
    with pytest.raises(media.MediaError, match="espaço livre") as error:
        media.check_space(tmp_path / "secreta", 1)
    assert "secreta" not in str(error.value)
