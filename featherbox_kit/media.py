"""Áudio e vídeo pelo ffmpeg, um programa externo instalado pelo usuário (sem Qt).

O arquivo recebido pode ser hostil: toda entrada passa por ``input_arguments``, que só deixa o
ffmpeg abrir aquele arquivo. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import ctypes
import functools
import json
import math
import os
import re
import shutil
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .programs import (
    ProgramCancelled,
    ProgramError,
    ProgramResult,
    find_program,
    is_script,
    run_program,
)

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
_QUERY_SECONDS = 60
MAX_STREAMS = 64
MAX_SECONDS = 24 * 3600
MAX_PACKETS = 5_000_000
SPARE_BYTES = 200_000_000  # folga em disco, além do que o trabalho deve ocupar
MAX_LOG = 1_000_000  # caracteres guardados do log: os últimos
MAX_MESSAGES = 64_000_000  # caracteres antes de desistir do arquivo

# Leitores aceitos. De fora ficam os que abrem outros arquivos a partir de uma lista (concat, hls,
# dash, image2): um texto "ffconcat" com nome de vídeo passaria só pelo limite de protocolos.
_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,asf,flv,"
    "wav,mp3,flac,ogg,aac,aiff,amr,w64,caf,"
    "loas,ac3,eac3,dts,mpegvideo,m4v,h264,hevc"  # faixas gravadas sem contêiner
)
# Opções de entrada para quem não monta o comando; os demais usam ``input_arguments``.
INPUT_LIMITS = ("-protocol_whitelist", "file", "-format_whitelist", _FORMATS)
_DETAILS = (
    "format=format_name,start_time,duration"
    ":stream=index,codec_type,codec_name,start_time,width,height,pix_fmt,color_transfer,"
    "channels,sample_rate"
    ":stream_disposition=attached_pic,timed_thumbnails"
    ":stream_tags=language:stream_side_data=rotation"
)
_HDR = ("smpte2084", "arib-std-b67")  # PQ e HLG
_UNREADABLE = "O arquivo está corrompido ou não é um áudio ou vídeo aceito."
# Linhas que -progress escreve no stderr, no meio das mensagens.
_PROGRESS = re.compile(
    r"(frame|fps|stream_\d+_\d+_\w+|bitrate|total_size|out_time|out_time_us|out_time_ms"
    r"|dup_frames|drop_frames|speed|progress)=\s*(\S*)\s*"
)


class MediaError(Exception):
    """Falha ao ler ou processar mídia. A mensagem pode ser mostrada ao usuário."""


class MediaCancelled(MediaError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str


@dataclass(frozen=True)
class Stream:
    index: int
    kind: str  # video, audio, subtitle, data...
    codec: str
    start: float
    width: int  # já com a rotação aplicada, como aparece na tela
    height: int
    rotation: int  # de 0 a 359, no sentido anti-horário; o ffmpeg já a aplica ao decodificar
    pix_fmt: str
    hdr: bool
    attached_pic: bool  # capa ou miniatura, e não vídeo
    channels: int
    sample_rate: int
    language: str  # vazio se não informado


@dataclass(frozen=True)
class Info:
    path: Path
    container: str  # nomes do ffmpeg, como "mov,mp4,m4a,3gp,3g2,mj2"
    start: float
    duration: float
    size: int
    streams: tuple[Stream, ...]

    @property
    def video(self) -> Stream | None:
        """A primeira faixa de vídeo que não é capa."""
        return next((s for s in self.streams if s.kind == "video" and not s.attached_pic), None)

    @property
    def audios(self) -> tuple[Stream, ...]:
        return tuple(s for s in self.streams if s.kind == "audio")


# -- programas ----------------------------------------------------------------
def find_tools() -> Tools:
    """Acha o ffmpeg e o ffprobe, de preferência na mesma pasta, para serem da mesma versão."""
    ffmpeg = find_program("ffmpeg")
    ffprobe = None
    if ffmpeg:
        beside = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
        ffprobe = str(beside) if beside.is_file() else find_program("ffprobe")
    if not ffmpeg or not ffprobe or is_script(ffmpeg) or is_script(ffprobe):
        raise MediaError(
            "Para trabalhar com áudio e vídeo é preciso ter o ffmpeg e o ffprobe neste "
            f"computador. Instale com: {INSTALL_FFMPEG}"
        )
    return Tools(ffmpeg, ffprobe)


def has_filter(tools: Tools, name: str) -> bool:
    """Se o ffmpeg instalado traz o filtro ``name``; nem toda versão traz todos."""
    result = _execute([tools.ffmpeg, "-hide_banner", "-filters"], None, timeout=_QUERY_SECONDS)
    # Cada linha: marcas, nome e o que entra e sai, como " T.. scale  V->V  Resize...".
    found = re.findall(
        r"^\s*\S+\s+(\S+)\s+\S+->\S+", result.stdout.decode("utf-8", "replace"), re.M
    )
    return name in found


def _execute(
    args: Sequence[str],
    cancel: threading.Event | None,
    *,
    on_line: Callable[[str], None] | None = None,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> ProgramResult:
    try:
        return run_program(args, on_line=on_line, cancel=cancel, timeout=timeout, cwd=cwd)
    except ProgramCancelled:
        raise MediaCancelled("Operação cancelada.") from None
    except ProgramError as error:
        raise MediaError(str(error)) from error


# -- leitura ------------------------------------------------------------------
def input_arguments(source: Path, *before: str) -> list[str]:
    """Argumentos para abrir ``source``, com as opções de ``before`` valendo só para esta entrada.

    Use sempre, em vez de escrever "-i": é o que impede o arquivo de abrir outros ou a rede. O
    caminho absoluto evita que um nome iniciado por "-" seja lido como opção.
    """
    return [*INPUT_LIMITS, *before, "-i", str(Path(source).resolve())]


def probe(tools: Tools, source: Path, cancel: threading.Event | None = None) -> Info:
    """Lê contêiner, duração e faixas, sem decodificar."""
    source = _existing(source)
    args = [tools.ffprobe, "-v", "error", "-show_entries", _DETAILS, "-of", "json"]
    result = _execute([*args, *input_arguments(source)], cancel, timeout=_QUERY_SECONDS)
    try:
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except ValueError:
        data = {}
    tracks = data.get("streams")
    if result.returncode or not tracks:
        raise MediaError(_UNREADABLE)
    if len(tracks) > MAX_STREAMS:
        raise MediaError(f"O arquivo tem {len(tracks)} faixas; o limite é {MAX_STREAMS}.")
    details = data.get("format", {})
    duration = _number(details.get("duration"))
    if duration is None or duration <= 0:
        raise MediaError(
            "O arquivo não informa uma duração válida. Converta-o para outro formato e tente de "
            "novo."
        )
    if duration > MAX_SECONDS:
        raise MediaError("O arquivo diz ter mais de 24 horas, e esse é o limite.")
    return Info(
        path=source,
        container=str(details.get("format_name", "")),
        start=_number(details.get("start_time")) or 0.0,
        duration=duration,
        size=source.stat().st_size,
        streams=tuple(_stream(track) for track in tracks),
    )


def packets(
    tools: Tools, source: Path, stream: Stream, cancel: threading.Event | None = None
) -> list[tuple[float | None, str]]:
    """Instante, em segundos, e marcas de cada pacote de ``stream``, na ordem do arquivo.

    O instante é None quando o arquivo não informa (comum em AVI). Nas marcas, "K" é quadro-chave
    e "D" é pacote que não deve ser mostrado. Não decodifica, mas lê o arquivo inteiro.
    """
    source = _existing(source)
    args = [tools.ffprobe, "-v", "error", "-select_streams", str(stream.index)]
    # Um a mais que o limite, para saber que passou; o ffprobe para ali, sem encher a memória.
    args += ["-read_intervals", f"%+#{MAX_PACKETS + 1}"]
    args += ["-show_entries", "packet=pts_time,flags", "-of", "compact=p=0"]
    seconds = _QUERY_SECONDS + source.stat().st_size / 10_000_000
    result = _execute([*args, *input_arguments(source)], cancel, timeout=seconds)
    if result.returncode:
        raise MediaError(_UNREADABLE)
    found = [
        (_number(match[1].decode()), match[2].decode())
        for match in re.finditer(rb"^pts_time=([^|\s]*)\|flags=(\w+)", result.stdout, re.M | re.A)
    ]
    if len(found) > MAX_PACKETS:
        raise MediaError("O arquivo tem pacotes demais para ser analisado.")
    return found


def _existing(source: Path) -> Path:
    source = Path(source).resolve()
    if source.is_dir():
        raise MediaError("Isto é uma pasta. Escolha um arquivo de áudio ou vídeo.")
    if not source.is_file():
        raise MediaError("O arquivo não foi encontrado.")
    if not source.stat().st_size:
        raise MediaError("O arquivo está vazio.")
    return source


def _stream(track: dict[str, Any]) -> Stream:
    sides = (side.get("rotation") for side in track.get("side_data_list", ()))
    turn = next((n for n in map(_number, sides) if n is not None), 0.0)
    rotation = round(turn) % 360
    width, height = _count(track.get("width")), _count(track.get("height"))
    if rotation in (90, 270):
        width, height = height, width
    marks = track.get("disposition", {})
    language = str(track.get("tags", {}).get("language", ""))
    valid = re.fullmatch(r"[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8}){0,4}", language)
    return Stream(
        index=_count(track.get("index")),
        kind=str(track.get("codec_type", "")),
        codec=str(track.get("codec_name", "")),
        start=_number(track.get("start_time")) or 0.0,
        width=width,
        height=height,
        rotation=rotation,
        pix_fmt=str(track.get("pix_fmt", "")),
        hdr=track.get("color_transfer") in _HDR,
        attached_pic=bool(marks.get("attached_pic") or marks.get("timed_thumbnails")),
        channels=_count(track.get("channels")),
        sample_rate=_count(track.get("sample_rate")),
        language=language if valid and language != "und" else "",
    )


def _number(value: Any) -> float | None:
    """Número finito, ou None: o texto vem do arquivo e pode ser qualquer coisa."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _count(value: Any) -> int:
    return max(0, int(_number(value) or 0))


# -- execução -----------------------------------------------------------------
def run(
    tools: Tools,
    arguments: Sequence[str],
    *,
    total: float = 0.0,
    on_progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
    cwd: Path | None = None,
    verbose: bool = False,
) -> str:
    """Executa o ffmpeg com ``arguments`` (entradas, opções e saídas) e devolve o fim do log.

    Monte as entradas com ``input_arguments``. Um destino que já existe é substituído, e em erro ou
    cancelamento o que foi gravado continua lá: use ``files.saving_to`` e passe o caminho parcial.

    ``total`` é a duração esperada, em segundos; com ela, ``on_progress`` recebe valores crescentes
    até 1.0. ``verbose`` inclui no log o que os filtros informam. O log pode ter o caminho do
    arquivo: não o mostre nem o registre.
    """
    guard = _ends_with_app()
    log: deque[str] = deque()
    kept = received = 0
    done = 0.0

    def follow(line: str) -> None:
        nonlocal kept, received, done
        guard()
        if match := _PROGRESS.fullmatch(line):
            if match[1] == "out_time_us" and total > 0 and match[2].isdecimal():
                now = min(0.99, int(match[2]) / 1_000_000 / total)
                if now > done:
                    done = now
                    if on_progress:
                        on_progress(now)
            return
        line = line[:MAX_LOG]
        log.append(line)
        kept += len(line) + 1
        received += len(line) + 1
        while kept > MAX_LOG + 1:
            kept -= len(log.popleft()) + 1
        if received > MAX_MESSAGES:
            raise MediaError("O arquivo tem erros demais e não pôde ser processado.")

    level = "info" if verbose else "error"
    options = ["-nostdin", "-hide_banner", "-nostats", "-y", "-loglevel", level]
    options += ["-progress", "pipe:2", "-stats_period", "0.5"]
    result = _execute([tools.ffmpeg, *options, *arguments], cancel, on_line=follow, cwd=cwd)
    text = "\n".join(log)
    if result.returncode:
        raise MediaError(_explain(text, arguments))
    if on_progress:
        on_progress(1.0)
    return text


def frame(
    tools: Tools,
    source: Path,
    seconds: float,
    cancel: threading.Event | None = None,
    *,
    filters: str = "",
    cwd: Path | None = None,
    max_side: int = 480,
) -> bytes:
    """Quadro do instante ``seconds``, contado do começo do arquivo, em PNG de até ``max_side``.

    ``filters`` são filtros de vídeo do ffmpeg, aplicados antes de reduzir. Para eles, o quadro está
    no instante zero. O texto é interpretado pelo ffmpeg: não ponha nele nada que venha do arquivo.
    """
    source = _existing(source)
    if not math.isfinite(seconds) or seconds < 0:
        raise MediaError("O instante escolhido não é válido.")
    side = max(16, int(max_side))
    shrink = f"scale=w='min(iw,{side})':h='min(ih,{side})':force_original_aspect_ratio=decrease"
    arguments = [
        *input_arguments(source, "-ss", f"{seconds:.6f}"),
        *("-map", "0:V:0", "-frames:v", "1", "-vf", f"{filters},{shrink}" if filters else shrink),
        *("-c:v", "png", "-f", "image2pipe", "pipe:1"),
    ]
    options = ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error"]
    command = [tools.ffmpeg, *options, *arguments]
    result = _execute(command, cancel, timeout=_QUERY_SECONDS, cwd=cwd)
    if result.returncode:
        raise MediaError(_explain(result.stderr.strip(), arguments))
    if not result.stdout:
        raise MediaError("Não há imagem nesse instante do vídeo.")
    return result.stdout


def _explain(log: str, arguments: Sequence[str]) -> str:
    if "No space left" in log:
        return "Não há espaço em disco suficiente."
    if "matches no streams" in log or "does not contain any stream" in log:
        return "O arquivo não tem a faixa de áudio ou vídeo necessária."
    if "Unknown encoder" in log:
        return "O ffmpeg instalado não tem o codificador necessário (use a versão completa)."
    if any(
        text in log for text in ("Invalid data found", "moov atom not found", "not on whitelist")
    ):
        return _UNREADABLE
    message = "O ffmpeg não conseguiu processar o arquivo."
    detail = _without_paths(log.rpartition("\n")[2], arguments)
    return f"{message} Detalhe: {detail}" if detail else message


def _without_paths(line: str, arguments: Sequence[str]) -> str:
    """A linha sem os caminhos de ``arguments``; vazia se ainda puder haver algum."""
    line = re.sub(r"^(\[[^\]]* @ [^\]]*\] )+", "", line)
    paths = [text for text in map(str, arguments) if Path(text).is_absolute()]
    for path in sorted(paths, key=len, reverse=True):
        line = line.replace(path, "arquivo")
    if re.search(r"[\\/]", line) or any(Path(path).name in line for path in paths):
        return ""
    return line[:200].strip()


def check_space(folder: Path, needed: int) -> None:
    """``MediaError`` se ``folder`` não tiver ``needed`` bytes livres e mais uma folga."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError as error:
        raise MediaError("Não foi possível consultar o espaço livre na pasta.") from error
    total = needed + SPARE_BYTES
    if free < total:
        need, left = (f"{size / 1e9:.1f}".replace(".", ",") for size in (total, free))
        raise MediaError(
            f"Não há espaço em disco suficiente: são necessários cerca de {need} GB e há {left} GB "
            "livres."
        )


# -- tempo em texto -----------------------------------------------------------
def parse_time(text: str) -> float:
    """Segundos de "83", "1:23", "01:02:03,5" ou "01:02:03.500"."""
    match = re.fullmatch(
        r"(?:(?:(\d{1,4}):)?(\d{1,4}):)?(\d{1,7})(?:[.,](\d{1,9}))?", text.strip(), re.ASCII
    )
    if match:
        hours, minutes, seconds = (int(part or 0) for part in match.groups()[:3])
        # Só a maior unidade passa de 59: "90:00" são 90 minutos.
        if (match[2] is None or seconds < 60) and (match[1] is None or minutes < 60):
            return hours * 3600 + minutes * 60 + seconds + float(f"0.{match[4] or 0}")
    raise MediaError("Tempo inválido. Use segundos, minutos:segundos ou horas:minutos:segundos.")


def format_time(seconds: float) -> str:
    """Tempo como 00:01:02,345, que ``parse_time`` lê de volta."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("O tempo não pode ser negativo nem infinito.")
    rest, thousandths = divmod(round(seconds * 1000), 1000)
    minutes, rest = divmod(rest, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{rest:02},{thousandths:03}"


# -- queda do app -------------------------------------------------------------
def _ends_with_app() -> Callable[[], None]:
    """Chame antes de abrir o ffmpeg; a função devolvida, depois, liga a vida dele à deste programa.

    Sem isso, se o app cair ou for encerrado à força, o ffmpeg continua até o fim do trabalho. É o
    Windows que o encerra, pelo fechamento do grupo ("job"). Só age na primeira chamada; se o
    sistema recusar, o trabalho segue sem essa proteção. Em outros sistemas, não faz nada.
    """
    if os.name != "nt":
        return lambda: None
    before = {pid for pid, _, _ in _processes()}
    waiting = True

    def attach() -> None:
        nonlocal waiting
        if waiting:
            waiting = False
            family = {os.getpid()}
            # Um atalho de instalador pode abrir o ffmpeg de verdade: os filhos dele também contam.
            for pid, parent, name in _processes():
                if pid in before or parent not in family:
                    continue
                if parent != os.getpid() or name.lower().startswith("ffmpeg"):
                    family.add(pid)
                    _join_job(pid)

    return attach


class _ProcessEntry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("usage", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("heap", ctypes.c_size_t),
        ("module", ctypes.c_uint32),
        ("threads", ctypes.c_uint32),
        ("parent", ctypes.c_uint32),
        ("priority", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
        ("name", ctypes.c_wchar * 260),
    ]


class _JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", ctypes.c_uint32),
        ("working_set", ctypes.c_size_t * 2),
        ("active", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32 * 2),
        ("counters", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


@functools.cache
def _kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, number, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p
    signatures = {
        "CreateToolhelp32Snapshot": (handle, number, number),
        "Process32FirstW": (ctypes.c_int, handle, pointer),
        "Process32NextW": (ctypes.c_int, handle, pointer),
        "CreateJobObjectW": (handle, pointer, ctypes.c_wchar_p),
        "SetInformationJobObject": (ctypes.c_int, handle, ctypes.c_int, pointer, number),
        "OpenProcess": (handle, number, ctypes.c_int, number),
        "AssignProcessToJobObject": (ctypes.c_int, handle, handle),
        "CloseHandle": (ctypes.c_int, handle),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, arguments
    return kernel


def _processes() -> list[tuple[int, int, str]]:
    """Número, número do pai e nome de cada processo; na prática, os mais antigos primeiro."""
    kernel = _kernel()
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return []
    found = []
    entry = _ProcessEntry(size=ctypes.sizeof(_ProcessEntry))
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((entry.pid, entry.parent, entry.name))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


@functools.cache
def _job() -> int | None:
    """Grupo que o Windows encerra quando este programa termina, porque só ele o mantém aberto."""
    kernel = _kernel()
    job = kernel.CreateJobObjectW(None, None)
    limits = _JobLimits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    size = ctypes.sizeof(limits)
    if job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), size):
        return job
    return None


def _join_job(pid: int) -> None:
    kernel, job = _kernel(), _job()
    process = kernel.OpenProcess(0x101, 0, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if process:
        if job:
            kernel.AssignProcessToJobObject(job, process)
        kernel.CloseHandle(process)
