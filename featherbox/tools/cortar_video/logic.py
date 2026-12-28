"""Corte de um trecho de vídeo (sem Qt).

Sem recodificar, um vídeo só pode começar num quadro-chave, e o ffmpeg costuma guardar no arquivo,
escondido, um pedaço do que veio antes. Como o corte pode servir para tirar algo do vídeo, cada
saída é comparada com o original, pacote a pacote, e recusada se tiver qualquer coisa de fora.

Os instantes são em segundos, desde o começo do arquivo. As funções bloqueiam: chame fora da thread
da interface.
"""

from __future__ import annotations

import contextlib
import json
import math
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from featherbox_kit import h264, media
from featherbox_kit.files import same_file
from featherbox_kit.programs import ProgramCancelled, ProgramError, run_program

SNAPS = ("anterior", "seguinte")
_MARGIN = 0.001  # os tempos são mostrados em milésimos
_SLACK = 0.002  # arredondamento dos instantes, que em MKV têm só milésimos
_EXACT_SLACK = 0.2
_EXACT_CRF = 18  # qualidade do corte exato, no libx264
_KEYFRAMES_BACK = 4
_USE_EXACT = "Use o corte exato."

# Extensão: parte do nome do contêiner na leitura e formato de gravação.
_COPY = {
    ".mp4": ("mp4", "mp4"),
    ".m4v": ("mp4", "mp4"),
    ".mov": ("mov", "mov"),
    ".mkv": ("matroska", "matroska"),
    ".webm": ("webm", "webm"),
    ".ts": ("mpegts", "mpegts"),
    ".mts": ("mpegts", "mpegts"),
    ".m2ts": ("mpegts", "mpegts"),
}


class CutError(Exception):
    """Falha no corte. A mensagem pode ser mostrada ao usuário."""


class Cancelled(CutError):
    """Encerrado a pedido do usuário."""


@dataclass
class Status:
    stage: str = ""
    fraction: float = 0.0


@dataclass(frozen=True)
class Source:
    info: media.Info
    keyframes: tuple[float, ...]
    copy_problem: str  # vazio quando dá para cortar sem recodificar
    times: tuple[float, ...] = ()  # instante de cada pacote de vídeo, na ordem do arquivo
    has_location: bool = False  # local da gravação nos metadados, que o corte mantém


@dataclass(frozen=True)
class Plan:
    asked_start: float
    asked_end: float
    start: float
    end: float
    exact: bool
    earlier: float | None  # quadro-chave antes do pedido (ou nele)
    later: float | None  # quadro-chave depois do pedido (ou nele)
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Result:
    path: Path
    start: float
    duration: float
    notes: tuple[str, ...]


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except media.MediaError as error:
        raise CutError(str(error)) from error


# -- leitura ------------------------------------------------------------------
def open_source(
    path: Path, *, tools: media.Tools | None = None, cancel: threading.Event | None = None
) -> Source:
    """Lê as faixas e os quadros-chave. Percorre o arquivo inteiro, sem decodificar."""
    with _readable_errors():
        tools = tools or media.find_tools()
        info = media.probe(tools, path, cancel)
        if info.video is None:
            raise CutError("O arquivo não tem vídeo para cortar.")
        source = _source(info, media.packets(tools, info.path, info.video, cancel))
        return replace(source, has_location=_has_location(tools, info, cancel))


def _has_location(tools: media.Tools, info: media.Info, cancel: threading.Event | None) -> bool:
    """Se os metadados que passam para o corte dizem onde o vídeo foi gravado."""
    command = [tools.ffprobe, "-v", "error", "-of", "json"]
    command += ["-show_entries", "format_tags:stream=codec_type:stream_tags"]
    try:
        result = run_program(
            [*command, *media.input_arguments(info.path)], cancel=cancel, timeout=60
        )
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except ProgramCancelled:
        raise Cancelled("Operação cancelada.") from None
    except (ProgramError, ValueError) as error:
        raise CutError("Não foi possível ler os metadados do vídeo.") from error
    kept = [s for s in data.get("streams", ()) if s.get("codec_type") != "data"]
    names = [
        name.lower() for item in (data.get("format", {}), *kept) for name in item.get("tags", {})
    ]
    return any("location" in n or "gps" in n or n.endswith("xyz") for n in names)


def _source(info: media.Info, packets: Sequence[tuple[float | None, str]]) -> Source:
    reader, _ = _COPY.get(info.path.suffix.lower(), ("", ""))
    if not reader or reader not in info.container.split(","):
        return Source(info, (), f"Este formato não permite cortar sem recodificar. {_USE_EXACT}")
    if not packets or any(time is None for time, _ in packets):
        return Source(info, (), f"O arquivo não informa o instante dos quadros. {_USE_EXACT}")
    # "D" marca o que uma lista de edição esconde: não é ponto de corte nem parte do trecho.
    shown = [time - info.start for time, flags in packets if "D" not in flags]
    keyframes = sorted(t - info.start for t, flags in packets if "K" in flags and "D" not in flags)
    if not keyframes:
        return Source(info, (), f"O vídeo não tem quadros-chave utilizáveis. {_USE_EXACT}")
    first = min(shown)
    times = []
    for time, flags in packets:
        time -= info.start
        times.append(math.inf if "D" in flags and time >= first else time)
    return Source(info, tuple(keyframes), "", tuple(times))


# -- plano --------------------------------------------------------------------
def plan(
    source: Source, start: float, end: float, *, exact: bool = False, snap: str = "anterior"
) -> Plan:
    """Onde o corte vai começar e terminar de verdade, com os avisos. Não executa nada."""
    if snap not in SNAPS:
        raise ValueError(snap)
    duration = source.info.duration
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0:
        raise CutError("O início e o fim precisam ser tempos válidos.")
    if start >= duration:
        raise CutError(f"O início passa do final do vídeo ({media.format_time(duration)}).")
    if end > duration + _MARGIN:
        raise CutError(f"O fim passa do final do vídeo ({media.format_time(duration)}).")
    end = min(end, duration)
    if start >= end:
        raise CutError("O início precisa vir antes do fim.")

    earlier = max((k for k in source.keyframes if k <= start + _MARGIN), default=None)
    later = min((k for k in source.keyframes if k >= start - _MARGIN), default=None)
    if earlier is None and _begins_on_keyframe(source):
        earlier = 0.0  # em alguns arquivos a imagem começa um instante depois do som
    if exact:
        notes = _exact_notes(source)
        return Plan(start, end, start, end, True, earlier, later, notes)
    if source.copy_problem:
        raise CutError(source.copy_problem)

    chosen = earlier if snap == "anterior" else later
    if chosen is None:
        other = "seguinte" if snap == "anterior" else "anterior"
        raise CutError(
            f"Não há quadro-chave {snap} a esse início. Use o quadro-chave {other} ou o corte "
            "exato."
        )
    if chosen >= end - _MARGIN:
        raise CutError(f"O próximo quadro-chave só vem depois do fim do trecho. {_USE_EXACT}")
    real_end = _real_end(source, chosen, end)
    notes = []
    if chosen < start - _MARGIN:
        notes.append(
            f"O corte começa em {media.format_time(chosen)}, no quadro-chave anterior: o trecho "
            f"entre esse instante e {media.format_time(start)} continua no vídeo. Se ele não pode "
            "aparecer, use o quadro-chave seguinte ou o corte exato."
        )
    elif chosen > start + _MARGIN:
        notes.append(
            f"O corte começa em {media.format_time(chosen)}, no quadro-chave seguinte: o trecho "
            f"entre {media.format_time(start)} e esse instante fica de fora."
        )
    if real_end < end - _MARGIN:
        notes.append(
            f"A imagem termina em {media.format_time(real_end)}, um pouco antes do pedido: os "
            "quadros seguintes dependem de outros que ficam depois do fim."
        )
    return Plan(start, end, chosen, real_end, False, earlier, later, (*notes, *_left_out(source)))


def _begins_on_keyframe(source: Source) -> bool:
    return bool(source.times) and source.keyframes[0] <= min(
        time for time in source.times if time >= -_MARGIN
    )


def _first_packet(source: Source, start: float) -> int:
    """Posição do quadro-chave em que o corte começa."""
    keyframe = next(k for k in source.keyframes if k >= start - _MARGIN)
    return source.times.index(keyframe)


def _stop_packet(source: Source, first: int, end: float) -> int:
    """Posição do primeiro pacote que fica de fora, a partir de ``first``.

    Os quadros B são gravados depois de um quadro que só aparece mais tarde. Por isso o corte para
    no primeiro que passa do fim, em vez de levar junto um quadro de fora do trecho.
    """
    times = source.times
    after = range(first + 1, len(times))
    return next((n for n in after if times[n] >= end - _MARGIN), len(times))


def _shown_times(source: Source, plan: Plan) -> list[float]:
    """Instantes dos quadros do trecho, na ordem do arquivo; o primeiro é o quadro-chave."""
    first = _first_packet(source, plan.start)
    stop = _stop_packet(source, first, plan.end)
    begin = source.times[first]
    return [time for time in source.times[first:stop] if time >= begin]


def _real_end(source: Source, start: float, end: float) -> float:
    if not source.times:
        return end
    first = _first_packet(source, start)
    stop = _stop_packet(source, first, end)
    last = max(source.times[first:stop])
    return min((time for time in source.times[stop:] if last < time < end), default=end)


def _left_out(source: Source) -> tuple[str, ...]:
    streams = source.info.streams
    notes = []
    if any(s.kind not in ("video", "audio", "subtitle") for s in streams):
        notes.append("Faixas de dados, como GPS e anexos, ficam de fora.")
    if sum(s.kind == "video" for s in streams) > 1:
        notes.append("Capa e outras faixas de vídeo ficam de fora.")
    return tuple(notes)


def _exact_notes(source: Source) -> tuple[str, ...]:
    notes = ["O corte exato recodifica o vídeo: demora mais e há uma pequena perda de qualidade."]
    if source.info.video and source.info.video.hdr:
        notes.append("O vídeo é HDR: as cores mudam no corte exato.")
    if any(s.kind == "subtitle" for s in source.info.streams):
        notes.append("As legendas ficam de fora do corte exato.")
    return (*notes, *_left_out(source))


def output_suffix(source: Source, exact: bool) -> str:
    """Extensão que o arquivo cortado precisa ter."""
    return ".mp4" if exact else source.info.path.suffix


def suggested_name(source: Source, plan: Plan) -> str:
    first, last = (
        media.format_time(t).partition(",")[0].replace(":", "-") for t in (plan.start, plan.end)
    )
    return f"{source.info.path.stem} ({first} a {last}){output_suffix(source, plan.exact)}"


# -- prévia -------------------------------------------------------------------
def last_frame(source: Source, plan: Plan) -> float:
    """Instante do último quadro do trecho; aproximado se o arquivo não informa os quadros."""
    if source.times and not plan.exact:
        return max(_shown_times(source, plan))
    inside = (time for time in source.times if plan.start <= time < plan.end)
    return max(inside, default=max(plan.start, plan.end - 0.1))


def preview(
    source: Source,
    seconds: float,
    *,
    tools: media.Tools | None = None,
    cancel: threading.Event | None = None,
    max_side: int = 480,
) -> bytes:
    """Imagem, em PNG, do primeiro quadro que aparece a partir de ``seconds``."""
    with _readable_errors():
        tools = tools or media.find_tools()
        # O salto pode parar adiante; os instantes continuam certos, e o filtro escolhe por eles.
        jump = _jump(source, seconds) if source.keyframes else max(0.0, seconds - 10)
        chosen = f"select='gte(t,{max(0.0, seconds - jump - _MARGIN):.6f})'"
        return media.frame(tools, source.info.path, jump, cancel, filters=chosen, max_side=max_side)


def _jump(source: Source, start: float) -> float:
    """De onde começar a decodificar para chegar em ``start``.

    O salto do ffmpeg pode parar num quadro-chave adiante (visto em TS); por isso, bem antes.
    """
    earlier = [k for k in source.keyframes if k <= start]
    return earlier[-_KEYFRAMES_BACK] if len(earlier) >= _KEYFRAMES_BACK else 0.0


# -- corte --------------------------------------------------------------------
def cut(
    source: Source,
    plan: Plan,
    partial: Path,
    *,
    tools: media.Tools | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
    gpu: bool = False,
) -> Result:
    """Grava o trecho em ``partial``, que deve vir de ``files.saving_to``.

    Em erro, inclusive na conferência, ``partial`` pode ter conteúdo: não o aproveite. ``gpu`` só
    vale para o corte exato: recodifica na placa de vídeo, se ela passar no teste; se não passar
    ou falhar, o corte é feito no processador, como sem a opção, e as notas avisam.
    """
    partial, status = Path(partial), status or Status()
    if same_file(partial, source.info.path):
        raise CutError("O arquivo original nunca é alterado. Escolha outro destino.")
    if partial.suffix.lower() != output_suffix(source, plan.exact).lower():
        raise CutError(f"O destino precisa terminar em {output_suffix(source, plan.exact)}.")
    with _readable_errors():
        tools = tools or media.find_tools()
        share = (plan.end - plan.start) / source.info.duration
        # Recodificado, o trecho pode ficar maior que o original.
        needed = source.info.size * share * (2 if plan.exact else 1)
        media.check_space(partial.parent, int(needed))
        if plan.exact:
            notes = _exact_cut(source, plan, partial, tools, status, cancel, gpu)
        else:
            notes = _copy_cut(source, plan, partial, tools, status, cancel)
        duration = media.probe(tools, partial, cancel).duration
    return Result(partial, plan.start, duration, (*plan.notes, *notes))


def _progress(status: Status, stage: str) -> Callable[[float], None]:
    status.stage, status.fraction = stage, 0.0

    def update(fraction: float) -> None:
        status.fraction = fraction

    return update


def _maps(subtitles: bool) -> list[str]:
    maps = ["-map", "0:V:0", "-map", "0:a?"]
    return [*maps, "-map", "0:s?"] if subtitles else maps


def _copy_cut(
    source: Source,
    plan: Plan,
    partial: Path,
    tools: media.Tools,
    status: Status,
    cancel: threading.Event | None,
) -> tuple[str, ...]:
    if source.copy_problem:
        raise CutError(source.copy_problem)
    subtitles = any(s.kind == "subtitle" for s in source.info.streams)
    notes: tuple[str, ...] = ()
    total = plan.end - plan.start
    while True:
        update = _progress(status, "Cortando")
        try:
            media.run(
                tools,
                [*_copy_arguments(source, plan, subtitles), str(partial.resolve())],
                total=total,
                on_progress=update,
                cancel=cancel,
            )
            break
        except media.MediaCancelled:
            raise
        except media.MediaError as error:
            if not subtitles:
                raise CutError(f"{error} Se continuar, use o corte exato.") from error
            subtitles = False
            notes = ("As legendas ficaram de fora: este formato não permite copiá-las.",)
    _check(source, plan, partial, subtitles, tools, _progress(status, "Conferindo"), cancel)
    return notes


def _copy_arguments(source: Source, plan: Plan, subtitles: bool) -> list[str]:
    """Copia desde o começo e descarta, um a um, os pacotes de fora do trecho.

    Saltar até o início com ``-ss`` seria mais rápido, mas guarda som e imagem anteriores ou erra o
    quadro-chave, conforme o formato.
    """
    shown = _shown_times(source, plan)
    # Também saem os quadros gravados depois do quadro-chave que aparecem antes dele.
    keep_video = f"between(pts*tb,{min(shown) - _MARGIN:.6f},{max(shown) + _MARGIN:.6f})"
    keep_other = f"gte(pts*tb,{plan.start - _MARGIN:.6f})"
    keep_audio = keep_other
    if not _reaches_end(source, plan):
        # O som de um pacote avança sobre o seguinte: o último precisa caber com folga no trecho.
        keep_audio += f"*lte(pts*tb+max(2*duration*tb,0.05),{plan.end:.6f})"
    return [
        *media.input_arguments(source.info.path, "-to", f"{plan.end:.6f}"),
        *_maps(subtitles),
        *("-c", "copy", "-map_chapters", "-1"),
        *("-bsf:v", f"noise=drop='not({keep_video})'"),
        *("-bsf:a", f"noise=drop='not({keep_audio})'"),
        *("-bsf:s", f"noise=drop='not({keep_other})'"),
        *("-output_ts_offset", f"{-plan.start:.6f}"),
        *("-f", _COPY[source.info.path.suffix.lower()][1]),
    ]


def _reaches_end(source: Source, plan: Plan) -> bool:
    return plan.end >= source.info.duration - _MARGIN


# -- conferência --------------------------------------------------------------
@dataclass(frozen=True)
class _Packet:
    start: float
    end: float
    size: int
    digest: str


def _check(
    source: Source,
    plan: Plan,
    partial: Path,
    subtitles: bool,
    tools: media.Tools,
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> None:
    """Recusa a saída que não tenha exatamente a imagem do trecho, ou que tenha som de fora dele.

    O comportamento do ffmpeg muda com o formato e a versão. Por isso o conteúdo de cada pacote é
    comparado com o do original, em vez de confiar nos instantes que a saída declara.
    """
    wrong = CutError(f"O ffmpeg não cortou no ponto previsto; nada foi salvo. {_USE_EXACT}")
    info = media.probe(tools, partial, cancel)
    if info.video is None:
        raise wrong
    shown = media.packets(tools, partial, info.video, cancel)
    if not shown or "K" not in shown[0][1] or any("D" in flags for _, flags in shown):
        raise wrong

    maps = _maps(subtitles)
    until = ("-to", f"{plan.end + 1:.6f}")
    length = min(plan.end + 1, source.info.duration)  # esta leitura é quase toda a espera
    original = _content(
        tools, source.info.path, maps, until, source.info.start, cancel, length, update
    )
    # Sem isto, o que uma lista de edição esconde ficaria de fora também da conferência.
    everything = ("-ignore_editlist", "1") if "mp4" in info.container else ()
    result = _content(tools, partial, maps, everything, 0.0, cancel)
    if len(original) != len(result):
        raise wrong

    times = _shown_times(source, plan)
    expected = [p.digest for p in original[0] if p.start >= times[0] - _SLACK]
    if [packet.digest for packet in result[0]] != expected[: len(times)]:
        raise wrong
    instants = [time for time, _ in shown if time is not None]
    if len(instants) != len(times):
        raise wrong
    if abs((max(instants) - min(instants)) - (max(times) - min(times))) > 0.2:
        raise wrong

    lowest = plan.start - _SLACK
    highest = plan.end + _SLACK
    whole = not _reaches_end(source, plan)  # no final, o último som pode passar da imagem
    kinds = ["audio"] * len(source.info.audios)
    for number in range(1, len(result)):
        audio = number <= len(kinds)
        allowed = {
            packet.digest
            for packet in original[number]
            if packet.start >= lowest
            and (packet.end if audio and whole else packet.start) <= highest
        }
        # Legenda vazia, de até 2 bytes, é o intervalo que o MP4 exige entre dois textos.
        if any(p.digest not in allowed and (audio or p.size > 2) for p in result[number]):
            raise wrong


def _content(
    tools: media.Tools,
    path: Path,
    maps: list[str],
    before: Sequence[str],
    origin: float,
    cancel: threading.Event | None,
    total: float = 0.0,
    update: Callable[[float], None] | None = None,
) -> list[list[_Packet]]:
    """Instante e resumo criptográfico de cada pacote, por faixa, na ordem do arquivo."""
    with tempfile.TemporaryDirectory(prefix="corte-", ignore_cleanup_errors=True) as folder:
        listing = Path(folder) / "pacotes.txt"
        media.run(
            tools,
            [
                *media.input_arguments(path, *before),
                *maps,
                *("-c", "copy", "-copyinkf", "-copyts", "-avoid_negative_ts", "disabled"),
                *("-f", "framehash", "-hash", "sha256", str(listing)),
            ],
            total=total,
            on_progress=update,
            cancel=cancel,
        )
        bases: dict[int, float] = {}
        found: list[list[_Packet]] = []
        with listing.open(encoding="ascii", errors="replace") as lines:
            for line in lines:
                if line.startswith("#tb "):
                    number, _, base = line[4:].partition(":")
                    over, _, under = base.partition("/")
                    bases[int(number)] = int(over) / int(under)
                    found.append([])
                elif not line.startswith("#"):
                    number, _, pts, duration, size, digest = line.split(",")[:6]
                    base = bases[int(number)]
                    # Sem instante, não há como provar que o pacote é do trecho.
                    start = int(pts) * base - origin if pts.strip(" -").isdecimal() else -math.inf
                    end = start + int(duration) * base
                    found[int(number)].append(_Packet(start, end, int(size), digest.strip()))
    return found


# -- corte exato --------------------------------------------------------------
def _exact_cut(
    source: Source,
    plan: Plan,
    partial: Path,
    tools: media.Tools,
    status: Status,
    cancel: threading.Event | None,
    gpu: bool = False,
) -> tuple[str, ...]:
    jump = _jump(source, plan.start)  # o que vem antes do início é descartado já decodificado
    before = ["-ss", f"{jump:.6f}", "-to", f"{plan.end:.6f}"] if jump else []
    encoder, unavailable = h264.choose(tools.ffmpeg, gpu, cancel)

    def encode(chosen: str) -> None:
        """Grava o trecho inteiro e confere; ``chosen`` é o codificador da placa, ou vazio."""
        video = ["-c:v", "libx264", "-crf", str(_EXACT_CRF), "-preset", "medium"]
        stage = "Recodificando"
        if chosen:
            video = h264.hardware_arguments(chosen, _EXACT_CRF)
            stage = "Recodificando na placa de vídeo"
        elif encoder:
            stage = "Refazendo no processador"
        media.run(
            tools,
            [
                *media.input_arguments(source.info.path, *before),
                *("-ss", f"{plan.start - jump:.6f}", "-to", f"{plan.end - jump:.6f}"),
                *_maps(subtitles=False),
                *("-map_chapters", "-1", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"),
                *(*video, "-pix_fmt", "yuv420p"),
                *("-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4"),
                str(partial.resolve()),
            ],
            total=plan.end - plan.start,
            on_progress=_progress(status, stage),
            cancel=cancel,
        )
        result = media.probe(tools, partial, cancel)
        if result.video is None:
            raise CutError("Não há imagem no trecho escolhido; nada foi salvo.")
        # O último quadro conta pelo instante em que aparece: a duração dele pode ser longa.
        shown = [t for t, _ in media.packets(tools, partial, result.video, cancel) if t is not None]
        if not shown or max(shown) - result.start > plan.end - plan.start + _EXACT_SLACK:
            raise CutError("O ffmpeg não cortou no ponto previsto; nada foi salvo.")

    # Uma falha da placa, ou um resultado dela que não passe na conferência, refaz no libx264.
    _, fallen = h264.with_fallback(
        encode,
        encoder,
        errors=(media.MediaError, CutError),
        cancelled=(media.MediaCancelled, Cancelled),
    )
    return (*unavailable, *fallen)
