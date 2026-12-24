"""Transcrição da gravação neste computador, com o Whisper comum às ferramentas (sem Qt).

Nada aqui usa a rede: o áudio só é lido, por um processo separado, e não gera arquivo nenhum.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path

from featherbox_kit import media
from featherbox_kit.download import format_bytes, total_size
from featherbox_kit.transcription import cuda, model, runner, system, worker
from featherbox_kit.transcription.runner import Status

from .transcript import Transcript, clock, from_segments

__all__ = [
    "AudioCancelled",
    "AudioError",
    "AudioResult",
    "MAX_SECONDS",
    "ModelMissing",
    "Status",
    "transcribe",
]

MAX_SECONDS = 4 * 3600  # o áudio inteiro fica na memória: cerca de 230 MB por hora
LONG_GAP = 60  # segundos sem fala que merecem conferência
REPEATS = 5  # a mesma frase seguida: sinal comum de invenção em trecho sem fala
MISSING = 30  # segundos que o arquivo pode anunciar a mais sem aviso
MAX_LISTED = 10


class AudioError(Exception):
    """A gravação não pôde ser transcrita; a mensagem pode ir para a tela."""


class AudioCancelled(AudioError):
    """Interrompido por quem pediu, antes da primeira fala."""


class ModelMissing(AudioError):
    """O modelo ainda não foi baixado. Baixar é decisão do usuário."""


@dataclass(frozen=True)
class AudioResult:
    transcript: Transcript
    complete: bool
    duration: float
    covered: float  # até que segundo da gravação há transcrição


class _Segments(list):
    """Falas já prontas. Se a GPU falha, o motor limpa a lista e recomeça na CPU: guarda as dela."""

    before: list[tuple[float, float, str]] = []

    def clear(self) -> None:
        self.before = list(self)
        super().clear()

    def best(self) -> list[tuple[float, float, str]]:
        return max(self.before, list(self), key=_end)


def transcribe(
    source: str | Path,
    models_dir: Path,
    *,
    language: str = "pt",
    status: Status | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] | None = None,
) -> AudioResult:
    """Transcreve áudio ou vídeo de até ``MAX_SECONDS``. Bloqueia: chame fora da interface.

    Cancelamento ou falha depois da primeira fala não joga nada fora: volta um resultado com
    ``complete=False`` e, no primeiro aviso, o motivo e até onde foi.

    ``status`` mostra a etapa, a fração feita e as falas já prontas. ``target`` troca o processo
    de transcrição nos testes. O programa que chama precisa de ``if __name__ == "__main__":``.
    """
    source = Path(source)
    status = status or Status()
    status.fraction, status.segments = 0.0, _Segments()
    segments = status.segments
    cancel = cancel or threading.Event()
    problem = ""
    try:
        tools = media.find_tools()
        status.stage = "Conferindo a gravação…"
        duration, warnings = _inspect(tools, source, cancel)
        folder, device, libraries = _engine(models_dir)
        try:
            result = runner.transcribe(
                source.resolve(),
                folder,
                ffmpeg=tools.ffmpeg,
                device=device.device,
                compute_type=device.compute_type,
                language=language,
                cpu_fallback=True,
                cuda_dirs=libraries,
                status=status,
                cancel=cancel,
                target=target or worker.run,
            )
        except runner.TranscriptionError as error:
            found = segments.best()
            if not found:
                raise
            problem = str(error)
        else:
            found, declared = result.segments, duration
            duration = result.duration or duration
            if duration < declared - MISSING:
                cut = (
                    f"O arquivo diz ter {clock(declared)}, mas só foi possível ler "
                    f"{clock(duration)}. A gravação pode estar danificada ou incompleta."
                )
                warnings = (cut, *warnings)
    except (media.MediaCancelled, runner.Cancelled):
        raise AudioCancelled("Transcrição cancelada.") from None
    except (media.MediaError, runner.TranscriptionError) as error:
        raise AudioError(str(error)) from None
    if not found:
        raise AudioError("Nenhuma fala foi reconhecida na gravação.")
    covered = duration
    if problem:
        covered = _end(found)
        stopped = (
            f"Transcrição incompleta: vai só até {clock(covered)} de {clock(duration)}. {problem} "
            "O que já estava pronto foi mantido; para ter o resto, transcreva de novo."
        )
        warnings = (stopped, *warnings)
    transcript = from_segments(found)
    warnings = (*warnings, *transcript.warnings, *_doubts(found, covered))
    transcript = replace(transcript, source=source.name, warnings=warnings)
    return AudioResult(transcript, not problem, duration, covered)


def _doubts(segments: list[tuple[float, float, str]], covered: float) -> tuple[str, ...]:
    """O que o usuário precisa conferir ouvindo; nada é apagado da transcrição."""
    gaps = []
    last = 0.0
    for start, end in [(start, end) for start, end, _ in segments] + [(covered, covered)]:
        if start - last > LONG_GAP:
            gaps.append((last, start))
        last = max(last, end)
    repeated = []
    for phrase, group in groupby(segments, key=lambda segment: _plain(segment[2])):
        same = list(group)
        if phrase and len(same) >= REPEATS:
            repeated.append((same[0][0], same[-1][1]))
    warnings = []
    if gaps:
        warnings.append(
            f"Mais de {LONG_GAP} segundos sem nenhuma fala reconhecida; confira na gravação se "
            f"houve mesmo silêncio: {_list(gaps)}."
        )
    if repeated:
        warnings.append(
            f"A mesma frase aparece {REPEATS} vezes seguidas ou mais. O modelo às vezes inventa "
            f"isso em trecho sem fala; confira na gravação: {_list(repeated)}."
        )
    return tuple(warnings)


def _plain(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.casefold()).split())


def _list(intervals: list[tuple[float, float]]) -> str:
    shown = ", ".join(f"{clock(start)} a {clock(end)}" for start, end in intervals[:MAX_LISTED])
    extra = len(intervals) - MAX_LISTED
    return f"{shown} e mais {extra}" if extra > 0 else shown


def _end(segments: list[tuple[float, float, str]]) -> float:
    return segments[-1][1] if segments else 0.0


def _engine(models_dir: Path) -> tuple[Path, system.Device, tuple[Path, ...]]:
    """Pasta do modelo, onde rodar e as bibliotecas da GPU, se houver."""
    shared = model.shared_dir(models_dir)
    found = model.locate(shared)
    if found is None:
        raise ModelMissing(
            "Para transcrever neste computador é preciso baixar uma vez o modelo Whisper large-v3 "
            f"({format_bytes(total_size(model.FILES))}, licença MIT)."
        )
    libraries = (cuda.folder(shared),)
    device = system.choose_device("auto", system.detect_gpu(), system.has_cuda_libraries(libraries))
    return found[0], device, libraries


def _inspect(
    tools: media.Tools, source: Path, cancel: threading.Event
) -> tuple[float, tuple[str, ...]]:
    """Duração e avisos; recusa o que não dá para transcrever antes de carregar o modelo."""
    warnings: tuple[str, ...] = ()
    try:
        info = media.probe(tools, source, cancel)
    except media.MediaCancelled:
        raise
    except media.MediaError as error:
        # Gravação de navegador costuma vir sem duração: vale o que o ffmpeg conseguir ler.
        try:
            duration = _measure(tools, source, cancel)
        except media.MediaCancelled:
            raise
        except media.MediaError:
            raise error from None
        warnings = ("O arquivo não informa a duração; confira se a transcrição foi até o fim.",)
    else:
        if not info.audios:
            raise AudioError(
                "O arquivo não tem faixa de áudio. Escolha a gravação que tem o som da reunião."
            )
        duration = info.duration
    if duration > MAX_SECONDS:
        raise AudioError(
            f"A gravação passa do limite de {MAX_SECONDS // 3600} horas. Divida-a em partes e "
            "transcreva uma de cada vez."
        )
    return duration, warnings


def _measure(tools: media.Tools, source: Path, cancel: threading.Event) -> float:
    """Duração do áudio, contada sem guardar nada; para logo que passar do limite."""
    total = MAX_SECONDS * 2
    seconds = 0.0

    class TooLong(Exception):
        pass

    def follow(fraction: float) -> None:
        nonlocal seconds
        if fraction < 1:  # 1.0 só marca o fim
            seconds = fraction * total
        if seconds > MAX_SECONDS:
            raise TooLong

    arguments = [*media.input_arguments(source), "-map", "0:a:0", "-f", "null", "-"]
    try:
        media.run(tools, arguments, total=total, on_progress=follow, cancel=cancel)
    except TooLong:
        pass
    return seconds
