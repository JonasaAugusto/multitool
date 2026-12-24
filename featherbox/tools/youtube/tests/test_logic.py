"""Nenhum teste acessa a internet: o yt-dlp é trocado por um cliente falso ou, com o ffmpeg
instalado, baixa de verdade um arquivo de um servidor local."""

import functools
import http.server
import os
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
    state.downloads, state.sound = 0, "saida.webm"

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
            state.downloads += 1
            state.during()
            data = {"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10}
            state.settings["progress_hooks"][0]({**data, "info_dict": {"vcodec": "none"}})
            folder = state.settings["paths"]["home"]
            names = {"ba/b": "saida.mp3", "bv*+ba/b": "saida.mp4"}
            path = os.path.join(folder, names.get(state.settings["format"], state.sound))
            with open(path, "wb") as file:
                file.write(b"conteudo")
            return {**info, "height": 720, "requested_downloads": [{"filepath": path}]}

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = Client
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(logic, "find_program", lambda name, env=None: f"C:/{name}.exe")
    tools = logic.media.Tools("C:/ffmpeg.exe", "C:/ffprobe.exe")
    monkeypatch.setattr(logic.media, "find_tools", lambda: tools)
    state.audios = ("faixa",)

    def probe(tools, path, cancel):
        assert path.read_bytes() == b"conteudo"
        return types.SimpleNamespace(audios=state.audios, duration=42.7)

    monkeypatch.setattr(logic.media, "probe", probe)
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


def test_sound(tmp_path, fake_client):
    status = logic.Status()
    outcome = logic.run(logic.Job(URL, logic.SOUND), tmp_path, status=status)
    assert outcome.path == tmp_path / "saida.webm" and outcome.name == "Título teste.webm"
    assert outcome.path.read_bytes() == b"conteudo" and logic.describe(outcome) == "Canal · 1:15"
    assert list(tmp_path.iterdir()) == [outcome.path]
    assert status.stage == "Conferindo o som…"
    assert "postprocessors" not in fake_client.settings  # nada converte nem regrava
    fake_client.info = {"duration": None}  # desconhecida: segue, com a duração do arquivo
    assert logic.run(logic.Job(URL, logic.SOUND), tmp_path).seconds == 42


@pytest.mark.parametrize(
    "info,message",
    [
        ({"duration": logic.MAX_SOUND_SECONDS + 1}, "mais de 5 horas"),
        ({"acodec": "none"}, "não tem som"),
        ({"entries": []}, "uma lista"),
        ({"ext": "mhtml"}, "não serve como som"),
    ],
)
def test_sound_refused_before_the_download(tmp_path, fake_client, info, message):
    fake_client.info = info
    with pytest.raises(logic.DownloadError, match=message):
        logic.run(logic.Job(URL, logic.SOUND), tmp_path)
    assert fake_client.downloads == 0 and not list(tmp_path.iterdir())


def test_sound_limit_is_only_for_this_mode(tmp_path, fake_client):
    fake_client.info = {"duration": logic.MAX_SOUND_SECONDS}
    assert logic.run(logic.Job(URL, logic.SOUND), tmp_path).path.is_file()
    fake_client.info = {"duration": logic.MAX_SOUND_SECONDS + 1}
    assert logic.run(logic.Job(URL, logic.AUDIO), tmp_path).path.is_file()


def test_sound_only_accepts_a_known_file_inside_the_folder(tmp_path, fake_client):
    folder = tmp_path / "saida"
    folder.mkdir()
    fake_client.sound = os.path.join("..", "..", "fora.webm")
    with pytest.raises(logic.DownloadError, match="sem gerar o arquivo"):
        logic.run(logic.Job(URL, logic.SOUND), folder)
    fake_client.sound = "saida.exe"
    with pytest.raises(logic.DownloadError, match="não serve como som"):
        logic.run(logic.Job(URL, logic.SOUND), folder)
    fake_client.sound, fake_client.audios = "saida.webm", ()
    with pytest.raises(logic.DownloadError, match="não tem som"):
        logic.run(logic.Job(URL, logic.SOUND), folder)
    assert not list(folder.iterdir())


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

    state = types.SimpleNamespace(folder=folder, name="clipe.mp4", requests=[])

    class Handler(http.server.SimpleHTTPRequestHandler):
        # Fixos: no Windows, os tipos vêm do registro e mudam de um computador para outro.
        extensions_map = {
            ".mp4": "video/mp4",
            ".webm": "audio/webm",
            ".m3u8": "application/x-mpegurl",
            "": "application/octet-stream",
        }

        def do_GET(self):
            state.requests.append(self.path)
            super().do_GET()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(folder))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}/"

    class Client(yt_dlp.YoutubeDL):
        def extract_info(self, url, *args, **options):
            assert url == URL
            return super().extract_info(address + state.name, *args, **options)

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Client)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield state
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
    assert codecs_of(outcome.path) == codecs


def codecs_of(path):
    probe = [logic.find_program("ffprobe"), "-v", "error", "-show_entries", "stream=codec_name"]
    found = subprocess.run(
        [*probe, "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True
    )
    return {line.strip(",") for line in found.stdout.split()}


def make(target, *arguments):
    subprocess.run([FFMPEG, "-loglevel", "error", *arguments, str(target)], check=True)


@pytest.fixture(name="output")
def output_fixture(tmp_path):
    folder = tmp_path / "saida"
    folder.mkdir()
    return folder


def test_real_sound_keeps_the_format(output, local_video):
    outcome = logic.run(logic.Job(URL, logic.SOUND), output)
    assert outcome.name == "clipe.mp4" and codecs_of(outcome.path) == {"h264", "aac"}
    assert outcome.path.read_bytes() == (local_video.folder / "clipe.mp4").read_bytes()
    assert outcome.seconds == 2
    local_video.name = "clipe.webm"
    source = local_video.folder / local_video.name
    make(source, "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libopus")
    outcome = logic.run(logic.Job(URL, logic.SOUND), output)
    assert outcome.name == "clipe.webm" and codecs_of(outcome.path) == {"opus"}
    assert outcome.path.read_bytes() == source.read_bytes()


def test_real_video_without_sound(output, local_video):
    local_video.name = "mudo.mp4"
    make(local_video.folder / "mudo.mp4", "-f", "lavfi", "-i", "testsrc=duration=1")
    with pytest.raises(logic.DownloadError, match="não tem som"):
        logic.run(logic.Job(URL, logic.SOUND), output)
    assert not list(output.iterdir())


def test_real_sound_from_a_list(output, local_video):
    """O som que só existe em lista (m3u8) é baixado pelo yt-dlp, e não pelo ffmpeg."""
    local_video.name = "lista.m3u8"
    playlist = local_video.folder / local_video.name
    tone = ["-f", "lavfi", "-i", "sine=duration=2", "-c:a", "aac", "-hls_time", "1"]
    make(playlist, *tone, "-hls_playlist_type", "vod")
    outcome = logic.run(logic.Job(URL, logic.SOUND), output)
    assert outcome.path.suffix == ".mp4" and codecs_of(outcome.path) == {"aac"}
    # Trechos que o yt-dlp não decifra: ele passaria a lista ao ffmpeg, que não pode abrir a rede.
    protected = '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="chave.bin"\n#EXTINF:'
    playlist.write_text(playlist.read_text("utf-8").replace("#EXTINF:", protected, 1), "utf-8")
    outcome.path.unlink()
    local_video.requests.clear()
    with pytest.raises(logic.DownloadError):
        logic.run(logic.Job(URL, logic.SOUND), output)
    assert set(local_video.requests) == {"/lista.m3u8"} and not list(output.iterdir())


@pytest.mark.parametrize("content", ["<!doctype html><p>Entre na sua conta</p>", "#EXTM3U\n"])
def test_sound_refuses_other_content(output, local_video, content):
    (local_video.folder / "clipe.mp4").write_text(content, "utf-8")
    with pytest.raises(logic.DownloadError, match="não é um áudio ou vídeo aceito"):
        logic.run(logic.Job(URL, logic.SOUND), output)
    assert not list(output.iterdir())


def test_real_sound_cancelled_in_the_middle(output, local_video):
    with open(local_video.folder / "clipe.mp4", "ab") as file:
        file.write(bytes(3_000_000))
    cancel, partial = threading.Event(), []

    class Watcher(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "fraction" and 0 < value < 1:
                partial.extend(output.rglob("*.part"))
                cancel.set()

    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job(URL, logic.SOUND), output, cancel=cancel, status=Watcher())
    assert partial and not list(output.iterdir())


def test_every_ffmpeg_step_has_the_input_limits(tmp_path):
    """Uma etapa nova no yt-dlp precisa entrar na lista, se a ferramenta puder usá-la."""
    from yt_dlp.postprocessor import ffmpeg

    limited = logic.options(logic.Job(URL), tmp_path, "ffmpeg", {})["postprocessor_args"]
    sound = logic.options(logic.Job(URL, logic.SOUND), tmp_path, "ffmpeg", {})
    assert sound["postprocessor_args"] == limited
    steps = {
        value.pp_key().lower()
        for name, value in vars(ffmpeg).items()
        if name.startswith("FFmpeg") and name.endswith("PP") and "Fixup" in name
    }
    assert steps - {"fixup"} | {"merger", "extractaudio", "videoremuxer", "metadata"} == {
        key.removesuffix("+ffmpeg_i") for key in limited
    }


@pytest.mark.parametrize("mode", ["video", "audio"])
def test_only_the_downloaded_file_is_opened(output, local_video, mode):
    """A lista aponta para uma mídia que já está na pasta do download."""
    make(output / "outro.ts", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac")
    text = "ffconcat version 1.0\nfile outro.ts\n"
    (local_video.folder / "clipe.mp4").write_text(text, "utf-8", newline="\n")
    with pytest.raises(logic.DownloadError):
        logic.run(logic.Job(URL, mode), output)
    assert not list(output.glob("*.mp3"))


@pytest.mark.parametrize("mode", ["video", "audio", "som"])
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
    assert mode != logic.SOUND or not list(folder.iterdir())
