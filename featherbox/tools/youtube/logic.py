"""Download de um vídeo do YouTube com yt-dlp (sem Qt). O yt-dlp só é importado ao baixar."""

from __future__ import annotations

import gc
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from featherbox_kit import media
from featherbox_kit.media import INPUT_LIMITS
from featherbox_kit.programs import find_program

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
INSTALL_DENO = "winget install --id DenoLand.Deno -e"
VIDEO, AUDIO = "video", "audio"
SOUND = "som"  # só o som, no formato em que o YouTube o guarda
MAX_SOUND_SECONDS = 5 * 3600  # quem transcreve lê o som inteiro na memória
SOUND_EXTENSIONS = ("m4a", "mp4", "webm", "opus", "ogg", "mp3", "aac", "ts", "mkv")
QUALITIES = ("melhor", "1080", "720", "480")

_HOSTS = frozenset(
    (
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    )
)
# Etapas do yt-dlp que abrem com o ffmpeg o arquivo baixado: ele só pode ler aquele arquivo.
_FFMPEG_STEPS = (
    "merger",
    "extractaudio",
    "videoremuxer",
    "metadata",
    "fixupm4a",
    "fixupm3u8",
    "fixupduplicatemoov",
    "fixupstretched",
    "fixuptimestamp",
    "fixupduration",
)
# O último termo só existe para avisar, antes de baixar, que o vídeo não tem som.
_SOUND_FORMAT = "ba[ext~='^(m4a|webm)$']/ba/b/b*"
_CANCELLED = "Download cancelado."
_NO_FILE = "O download terminou sem gerar o arquivo. Tente de novo."
_WRONG_TYPE = "O YouTube entregou um tipo de arquivo que não serve como som."
_NO_SOUND = "Este vídeo não tem som."
_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class DownloadError(Exception):
    """Mensagem pronta para mostrar ao usuário."""


class Cancelled(DownloadError):
    pass


@dataclass(frozen=True)
class Job:
    url: str
    mode: str = VIDEO
    quality: str = "melhor"


@dataclass
class Status:
    stage: str = ""
    fraction: float = 0.0


@dataclass(frozen=True)
class Outcome:
    path: Path
    name: str
    title: str
    channel: str
    seconds: int
    height: int


def parse_url(text: str) -> str:
    """Valida o link e devolve o endereço canônico do vídeo (sem playlist nem rastreadores)."""
    text = text.strip()
    if not text:
        raise DownloadError("Cole o link de um vídeo do YouTube.")
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        raise DownloadError("Este link não é válido.") from None
    path = [p for p in parts.path.split("/") if p]
    video = ""
    if parts.scheme not in ("http", "https"):
        raise DownloadError("Este link não é válido.")
    if host in ("youtu.be", "www.youtu.be"):
        video = path[0] if path else ""
    elif host in _HOSTS:
        if path[:1] == ["watch"]:
            video = parse_qs(parts.query).get("v", [""])[0]
        elif len(path) >= 2 and path[0] in ("shorts", "embed", "live", "v"):
            video = path[1]
        elif path[:1] == ["playlist"]:
            raise DownloadError("Este link é de uma playlist. Abra um vídeo dela e copie o link.")
    else:
        raise DownloadError("Só aceito links do YouTube (youtube.com ou youtu.be).")
    if not _ID.fullmatch(video):
        raise DownloadError("Não encontrei um vídeo neste link. Copie o endereço do próprio vídeo.")
    return f"https://www.youtube.com/watch?v={video}"


def js_runtimes() -> dict[str, dict[str, str]]:
    """O YouTube exige executar JavaScript: usa o Deno ou o Node.js já instalado."""
    found = {name: find_program(name) for name in ("deno", "node")}
    return {name: {"path": path} for name, path in found.items() if path}


def options(job: Job, folder: Path, ffmpeg: str, runtimes: dict[str, Any]) -> dict[str, Any]:
    """Parâmetros do yt-dlp."""
    result: dict[str, Any] = {
        "outtmpl": {"default": "saida.%(ext)s"},
        "paths": {"home": str(folder)},
        "ffmpeg_location": ffmpeg,
        "postprocessor_args": {f"{step}+ffmpeg_i": list(INPUT_LIMITS) for step in _FFMPEG_STEPS},
        "js_runtimes": runtimes,
        "noplaylist": True,
        "cachedir": False,  # nada fica guardado fora da pasta temporária
        "quiet": True,
        "noprogress": True,
        "socket_timeout": 20,
        "retries": 5,
        "fragment_retries": 5,
    }
    metadata = {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False}
    if job.mode == SOUND:
        return {
            **result,
            "format": _SOUND_FORMAT,
            # Listas (m3u8) são baixadas pelo próprio yt-dlp. Se ele ainda recorrer ao ffmpeg,
            # os limites impedem o ffmpeg de abrir a rede.
            "external_downloader": "native",
            "external_downloader_args": {"ffmpeg_i": list(INPUT_LIMITS)},
        }
    if job.mode == AUDIO:
        extract = {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "0",  # VBR, a melhor do MP3
        }
        return {**result, "format": "ba/b", "postprocessors": [extract, metadata]}
    resolution = "res" if job.quality == "melhor" else f"res:{job.quality}"
    return {
        **result,
        "format": "bv*+ba/b",
        # Na mesma resolução, H.264 e AAC: tocam em qualquer programa.
        "format_sort": [resolution, "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}, metadata],
    }


class _Logger:
    """Recebe as mensagens do yt-dlp; serve de ponto de cancelamento durante a consulta."""

    def __init__(self, cancel: threading.Event) -> None:
        self._cancel = cancel

    def debug(self, message: str) -> None:
        if self._cancel.is_set():
            raise Cancelled(_CANCELLED)

    def warning(self, message: str) -> None:
        pass

    error = warning


def run(
    job: Job,
    folder: Path,
    *,
    cancel: threading.Event | None = None,
    status: Status | None = None,
) -> Outcome:
    """Baixa para `folder`. Bloqueia; chame fora da thread da interface."""
    cancel, status = cancel or threading.Event(), status or Status()
    url = parse_url(job.url)
    if job.mode not in (VIDEO, AUDIO, SOUND) or job.quality not in QUALITIES:
        raise DownloadError("Opção de download desconhecida.")
    ffmpeg = find_program("ffmpeg")
    if not ffmpeg:
        raise DownloadError(f"Falta o ffmpeg. Instale no terminal: {INSTALL_FFMPEG}")
    if job.mode == SOUND:
        return _run_sound(job, url, folder, cancel, status)
    info = _fetch(job, url, folder, ffmpeg, cancel, status)

    extension = "mp3" if job.mode == AUDIO else "mp4"
    path = folder / f"saida.{extension}"
    if not path.is_file() or not path.stat().st_size:
        raise DownloadError(_NO_FILE)
    height = 0 if job.mode == AUDIO else int(info.get("height") or 0)
    return _outcome(path, info, int(info.get("duration") or 0), height)


def _outcome(path: Path, info: dict[str, Any], seconds: int, height: int) -> Outcome:
    title = str(info.get("title") or "video")
    channel = str(info.get("channel") or info.get("uploader") or "")
    return Outcome(path, f"{safe_name(title)}{path.suffix}", title, channel, seconds, height)


def _run_sound(
    job: Job, url: str, folder: Path, cancel: threading.Event, status: Status
) -> Outcome:
    """Baixa em uma subpasta e só entrega a `folder` o arquivo conferido; em falha, nada fica."""
    work = Path(tempfile.mkdtemp(prefix="som-", dir=folder)).resolve()
    try:
        tools = media.find_tools()
        info = _fetch(job, url, work, tools.ffmpeg, cancel, status)
        path = _sound_file(info, work)
        status.stage, status.fraction = "Conferindo o som…", 0.0
        details = media.probe(tools, path, cancel)
        if not details.audios:
            raise DownloadError(_NO_SOUND)
        if cancel.is_set():
            raise Cancelled(_CANCELLED)
        target = path.replace(folder / f"saida{path.suffix.lower()}")
        return _outcome(target, info, int(info.get("duration") or details.duration), 0)
    # Erro novo, sem o rastro do original: ele manteria aberto o arquivo do yt-dlp, e o Windows
    # não apaga arquivo aberto.
    except (Cancelled, media.MediaCancelled):
        failure: DownloadError = Cancelled(_CANCELLED)
    except (DownloadError, media.MediaError) as error:
        failure = DownloadError(str(error))
    finally:
        _discard(work)
    raise failure


def _discard(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
    if work.exists():
        gc.collect()  # o yt-dlp pode deixar o arquivo aberto em objetos que se referem entre si
        shutil.rmtree(work, ignore_errors=True)


def _sound_file(info: dict[str, Any], work: Path) -> Path:
    """O arquivo que o yt-dlp informou, só se estiver em `work` e tiver uma extensão aceita."""
    downloads = info.get("requested_downloads") or [{}]
    path = Path(str(downloads[0].get("filepath") or "")).resolve()
    if path.parent != work or not path.is_file() or not path.stat().st_size:
        raise DownloadError(_NO_FILE)
    if path.suffix[1:].lower() not in SOUND_EXTENSIONS:
        raise DownloadError(_WRONG_TYPE)
    return path


def _check_sound(info: dict[str, Any]) -> None:
    """Recusa, antes de baixar, o que a consulta já mostra que não serve."""
    if "entries" in info:
        raise DownloadError("Este link leva a uma lista, e não a um vídeo.")
    if info.get("acodec") == "none":
        raise DownloadError(_NO_SOUND)
    if (info.get("duration") or 0) > MAX_SOUND_SECONDS:
        hours = MAX_SOUND_SECONDS // 3600
        raise DownloadError(f"O vídeo tem mais de {hours} horas, o limite para baixar só o som.")
    if info.get("ext") and info["ext"] not in SOUND_EXTENSIONS:
        raise DownloadError(_WRONG_TYPE)


def _fetch(
    job: Job, url: str, folder: Path, ffmpeg: str, cancel: threading.Event, status: Status
) -> dict[str, Any]:
    """Consulta e baixa; devolve o que o yt-dlp informa."""
    status.stage = "Consultando o vídeo…"

    import yt_dlp

    def progress(data: dict[str, Any]) -> None:
        if cancel.is_set():
            raise Cancelled(_CANCELLED)
        if data.get("status") != "downloading":
            return
        only_audio = job.mode == SOUND or (data.get("info_dict") or {}).get("vcodec") == "none"
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        status.stage = "Baixando o áudio" if only_audio else "Baixando o vídeo"
        status.fraction = min(1.0, (data.get("downloaded_bytes") or 0) / total) if total else 0.0

    def finishing(data: dict[str, Any]) -> None:
        if cancel.is_set():
            raise Cancelled(_CANCELLED)
        status.stage, status.fraction = "Finalizando o arquivo…", 0.0

    settings = {
        **options(job, folder, ffmpeg, js_runtimes()),
        "logger": _Logger(cancel),
        "progress_hooks": [progress],
        "postprocessor_hooks": [finishing],
    }
    try:
        with yt_dlp.YoutubeDL(settings) as client:
            info = client.extract_info(url, download=False)
            if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
                raise DownloadError("Transmissão ao vivo: espere terminar para baixar.")
            if job.mode == SOUND:
                _check_sound(info)
            if cancel.is_set():
                raise Cancelled(_CANCELLED)
            return client.process_ie_result(info, download=True)
    except DownloadError:
        raise
    except Exception as error:
        if cancel.is_set():
            raise Cancelled(_CANCELLED) from None
        raise DownloadError(explain(str(error))) from error


def safe_name(title: str) -> str:
    """Nome de arquivo válido no Windows a partir do título."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = re.sub(r"\s+", " ", name).strip()[:120].strip(" .")
    if not name or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        return f"video {name}".strip()
    return name


def free_path(folder: Path, name: str) -> Path:
    """Caminho que não sobrescreve nada: "nome (2).mp3" se "nome.mp3" já existir."""
    path, number = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({number}){Path(name).suffix}"
        number += 1
    return path


def explain(message: str) -> str:
    """Traduz os erros comuns do yt-dlp."""
    text = _ANSI.sub("", message).removeprefix("ERROR: ").strip()
    lower = text.lower()
    known = (
        (("private video",), "Este vídeo é privado."),
        (("confirm your age", "age-restricted"), "Vídeo com restrição de idade: exige login."),
        (("members-only", "join this channel"), "Vídeo exclusivo para membros do canal."),
        (
            ("not a bot", "http error 429"),
            "O YouTube bloqueou os downloads por um tempo. Tente mais tarde.",
        ),
        (("in your country", "geo restrict"), "Este vídeo não está disponível no seu país."),
        (("drm",), "Este vídeo é protegido e não pode ser baixado."),
        (
            ("unavailable", "has been removed", "not available"),
            "Este vídeo não está disponível (removido, bloqueado ou link errado).",
        ),
        (
            ("getaddrinfo", "timed out", "failed to resolve", "connection", "network"),
            "Sem conexão com o YouTube. Confira a internet e tente de novo.",
        ),
        (("no space left",), "Não há espaço em disco suficiente."),
        (
            ("http error 403", "requested format", "signature", "n challenge"),
            "O YouTube recusou o download. Costuma ser mudança no site: atualize o yt-dlp.",
        ),
    )
    for terms, friendly in known:
        if any(term in lower for term in terms):
            return friendly
    return f"Não foi possível baixar: {text[:200] or 'sem detalhes.'}"


def describe(outcome: Outcome) -> str:
    minutes, seconds = divmod(outcome.seconds, 60)
    hours, minutes = divmod(minutes, 60)
    length = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
    parts = [outcome.channel, length if outcome.seconds else ""]
    if outcome.height:
        parts.append(f"{outcome.height}p")
    return " · ".join(p for p in parts if p)
