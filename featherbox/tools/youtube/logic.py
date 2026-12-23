"""Download de um vídeo do YouTube com yt-dlp (sem Qt). O yt-dlp só é importado ao baixar."""

from __future__ import annotations

import os
import re
import shutil
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from featherbox.core.media import INPUT_LIMITS

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
INSTALL_DENO = "winget install --id DenoLand.Deno -e"
VIDEO, AUDIO = "video", "audio"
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


def find_program(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """Procura no PATH e no atalho do winget (o PATH do app pode ser anterior à instalação)."""
    env = os.environ if env is None else env
    # No Windows, which(nome) também olha a pasta atual: aqui só valem entradas absolutas do PATH.
    for folder in env.get("PATH", "").split(os.pathsep):
        if Path(folder).is_absolute() and (found := shutil.which(os.path.join(folder, name))):
            return found
    local = env.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
        if link.is_file():
            return str(link)
    return None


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
            raise Cancelled("Download cancelado.")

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
    if job.mode not in (VIDEO, AUDIO) or job.quality not in QUALITIES:
        raise DownloadError("Opção de download desconhecida.")
    ffmpeg = find_program("ffmpeg")
    if not ffmpeg:
        raise DownloadError(f"Falta o ffmpeg. Instale no terminal: {INSTALL_FFMPEG}")
    status.stage = "Consultando o vídeo…"

    import yt_dlp

    def progress(data: dict[str, Any]) -> None:
        if cancel.is_set():
            raise Cancelled("Download cancelado.")
        if data.get("status") != "downloading":
            return
        only_audio = (data.get("info_dict") or {}).get("vcodec") == "none"
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        status.stage = "Baixando o áudio" if only_audio else "Baixando o vídeo"
        status.fraction = min(1.0, (data.get("downloaded_bytes") or 0) / total) if total else 0.0

    def finishing(data: dict[str, Any]) -> None:
        if cancel.is_set():
            raise Cancelled("Download cancelado.")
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
            if cancel.is_set():
                raise Cancelled("Download cancelado.")
            info = client.process_ie_result(info, download=True)
    except DownloadError:
        raise
    except Exception as error:
        if cancel.is_set():
            raise Cancelled("Download cancelado.") from None
        raise DownloadError(explain(str(error))) from error

    extension = "mp3" if job.mode == AUDIO else "mp4"
    path = folder / f"saida.{extension}"
    if not path.is_file() or not path.stat().st_size:
        raise DownloadError("O download terminou sem gerar o arquivo. Tente de novo.")
    title = str(info.get("title") or "video")
    return Outcome(
        path,
        f"{safe_name(title)}.{extension}",
        title,
        str(info.get("channel") or info.get("uploader") or ""),
        int(info.get("duration") or 0),
        0 if job.mode == AUDIO else int(info.get("height") or 0),
    )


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
