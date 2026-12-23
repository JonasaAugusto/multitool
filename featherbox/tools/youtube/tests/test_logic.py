"""Nenhum teste acessa a internet: o yt-dlp é trocado por um cliente falso ou, com o ffmpeg
instalado, baixa de verdade um arquivo de um servidor local."""

import functools
import http.server
import subprocess
import sys
import threading
import types

import pytest

from .. import logic

ID = "abcDEF_-123"
URL = f"https://www.youtube.com/watch?v={ID}"


@pytest.mark.parametrize(
    "text",
    [
        URL,
        f"  {URL}&list=PL123&index=2&t=30s ",
        f"youtube.com/watch?v={ID}",
        f"https://youtu.be/{ID}?si=rastreador",
        f"https://m.youtube.com/watch?v={ID}",
        f"https://music.youtube.com/watch?v={ID}",
        f"https://www.youtube.com/shorts/{ID}",
        f"https://www.youtube.com/live/{ID}?feature=share",
    ],
)
def test_accepts_youtube_links(text):
    assert logic.parse_url(text) == URL


@pytest.mark.parametrize(
    "text,message",
    [
        ("", "Cole o link"),
        ("https://example.com/watch?v=" + ID, "Só aceito"),
        (f"https://youtube.com.example.com/watch?v={ID}", "Só aceito"),
        (f"https://example.com@evil.test/watch?v={ID}", "Só aceito"),
        ("https://www.youtube.com/playlist?list=PL123", "playlist"),
        ("https://www.youtube.com/@canal", "Não encontrei"),
        ("https://www.youtube.com/watch?v=curto", "Não encontrei"),
        (f"file://youtube.com/watch?v={ID}", "não é válido"),
        ("https://[youtube.com/watch", "não é válido"),
    ],
)
def test_rejects_other_links(text, message):
    with pytest.raises(logic.DownloadError, match=message):
        logic.parse_url(text)


def test_options(tmp_path):
    audio = logic.options(logic.Job(URL, "audio"), tmp_path, "ffmpeg", {})
    assert audio["format"] == "ba/b"
    assert audio["postprocessors"][0]["preferredcodec"] == "mp3"
    video = logic.options(logic.Job(URL, "video", "720"), tmp_path, "ffmpeg", {})
    assert video["format_sort"][0] == "res:720" and video["merge_output_format"] == "mp4"
    assert video["noplaylist"] and video["cachedir"] is False


@pytest.mark.parametrize(
    "title,expected",
    [
        ('AC/DC: "Ao vivo"?', "AC DC Ao vivo"),
        ("Canção...", "Canção"),
        ("CON", "video CON"),
        ("???", "video"),
        ("a" * 300, "a" * 120),
    ],
)
def test_safe_name(title, expected):
    assert logic.safe_name(title) == expected


def test_explain():
    assert "privado" in logic.explain("\x1b[0;31mERROR:\x1b[0m [youtube] x: Private video. Sign in")
    assert "não está disponível" in logic.explain("[youtube] x: This video is unavailable")
    assert "internet" in logic.explain("Failed to resolve 'www.youtube.com' (getaddrinfo failed)")
    assert "atualize o yt-dlp" in logic.explain("HTTP Error 403: Forbidden")
    assert logic.explain("algo novo") == "Não foi possível baixar: algo novo"


@pytest.fixture(name="fake_client")
def fake_client_fixture(monkeypatch):
    """Imita yt_dlp.YoutubeDL e grava as opções recebidas."""
    state = types.SimpleNamespace(settings=None, info={}, error=None, during=lambda: None)

    class Client:
        def __init__(self, settings):
            state.settings = settings

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download):
            assert url == URL and download is False
            if state.error:
                raise state.error
            return {"title": "Título: teste", "channel": "Canal", "duration": 75, **state.info}

        def process_ie_result(self, info, download):
            assert download is True
            state.during()
            data = {"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10}
            state.settings["progress_hooks"][0]({**data, "info_dict": {"vcodec": "none"}})
            folder = state.settings["paths"]["home"]
            extension = "mp3" if state.settings["format"] == "ba/b" else "mp4"
            with open(f"{folder}/saida.{extension}", "wb") as file:
                file.write(b"conteudo")
            return {**info, "height": 720}

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = Client
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(logic, "find_program", lambda name, env=None: f"C:/{name}.exe")
    return state


def test_download(tmp_path, fake_client):
    status = logic.Status()
    outcome = logic.run(logic.Job(URL, "audio"), tmp_path, status=status)
    assert outcome.name == "Título teste.mp3" and outcome.path.read_bytes() == b"conteudo"
    assert (status.stage, status.fraction) == ("Baixando o áudio", 0.5)
    assert logic.describe(outcome) == "Canal · 1:15"
    assert fake_client.settings["js_runtimes"]["node"] == {"path": "C:/node.exe"}
    video = logic.run(logic.Job(URL, "video"), tmp_path)
    assert video.name.endswith(".mp4") and logic.describe(video).endswith("720p")


def test_download_errors(tmp_path, fake_client, monkeypatch):
    fake_client.info = {"is_live": True}
    with pytest.raises(logic.DownloadError, match="ao vivo"):
        logic.run(logic.Job(URL), tmp_path)
    fake_client.info, fake_client.error = {}, RuntimeError("ERROR: Video unavailable")
    with pytest.raises(logic.DownloadError, match="não está disponível"):
        logic.run(logic.Job(URL), tmp_path)
    monkeypatch.setattr(logic, "find_program", lambda name, env=None: None)
    with pytest.raises(logic.DownloadError, match="ffmpeg"):
        logic.run(logic.Job(URL), tmp_path)


def test_cancel(tmp_path, fake_client):
    cancel = threading.Event()
    fake_client.during = cancel.set
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job(URL), tmp_path, cancel=cancel)
    assert not list(tmp_path.iterdir())


FFMPEG = logic.find_program("ffmpeg")


@pytest.fixture(name="local_video")
def local_video_fixture(tmp_path, monkeypatch):
    """yt-dlp real, com o link do YouTube desviado para um vídeo servido por este computador."""
    if not FFMPEG:
        pytest.skip("ffmpeg não instalado")
    import yt_dlp

    folder = tmp_path / "servidor"
    folder.mkdir()
    command = [FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10"]
    command += ["-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-pix_fmt", "yuv420p"]
    subprocess.run([*command, str(folder / "clipe.mp4")], check=True)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(folder))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}/clipe.mp4"

    class Client(yt_dlp.YoutubeDL):
        def extract_info(self, url, *args, **options):
            assert url == URL
            return super().extract_info(address, *args, **options)

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Client)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("mode,codecs", [("video", {"h264", "aac"}), ("audio", {"mp3"})])
def test_real_download_from_a_local_server(tmp_path, local_video, mode, codecs):
    folder = tmp_path / "saida"
    folder.mkdir()
    status = logic.Status()
    outcome = logic.run(logic.Job(URL, mode), folder, status=status)
    assert outcome.name == ("clipe.mp4" if mode == "video" else "clipe.mp3")
    assert status.stage == "Finalizando o arquivo…"
    probe = [logic.find_program("ffprobe"), "-v", "error", "-show_entries", "stream=codec_name"]
    found = subprocess.run(
        [*probe, "-of", "csv=p=0", str(outcome.path)], capture_output=True, text=True, check=True
    )
    assert {line.strip(",") for line in found.stdout.split()} == codecs


def test_every_ffmpeg_step_has_the_input_limits(tmp_path):
    """Uma etapa nova no yt-dlp precisa entrar na lista, se a ferramenta puder usá-la."""
    from yt_dlp.postprocessor import ffmpeg

    limited = logic.options(logic.Job(URL), tmp_path, "ffmpeg", {})["postprocessor_args"]
    steps = {
        value.pp_key().lower()
        for name, value in vars(ffmpeg).items()
        if name.startswith("FFmpeg") and name.endswith("PP") and "Fixup" in name
    }
    assert steps - {"fixup"} | {"merger", "extractaudio", "videoremuxer", "metadata"} == {
        key.removesuffix("+ffmpeg_i") for key in limited
    }


@pytest.mark.parametrize("mode", ["video", "audio"])
def test_downloaded_file_never_opens_another(tmp_path, local_video, mode):
    """O servidor entrega, no lugar do vídeo, um texto que aponta para outra mídia do disco."""
    server, other = tmp_path / "servidor", tmp_path / "outro.m4a"
    tone = ["-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac"]
    subprocess.run([FFMPEG, "-loglevel", "error", *tone, str(other)], check=True)
    (server / "clipe.mp4").write_text(
        '<?xml version="1.0"?>\n<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
        'mediaPresentationDuration="PT1S" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011">'
        '<Period><AdaptationSet mimeType="audio/mp4"><Representation id="0" bandwidth="1000">'
        f"<BaseURL>{other.as_posix()}</BaseURL></Representation></AdaptationSet></Period></MPD>",
        "utf-8",
        newline="\n",
    )
    folder = tmp_path / "saida"
    folder.mkdir()
    with pytest.raises(logic.DownloadError):
        logic.run(logic.Job(URL, mode), folder)
    assert not [path for path in folder.iterdir() if b"ftyp" in path.read_bytes()[:16]]
    assert not list(folder.glob("*.mp3"))
