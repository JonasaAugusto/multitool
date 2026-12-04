"""Execução da transcrição e formatos de saída, sem Qt.

Reuso fora do app: `transcribe(source, model_folder, ...)` devolve um `Result`.
"""

from __future__ import annotations

import multiprocessing
import queue as queue_module
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from featherbox.tools.transcricao import worker

FORMATS = ("txt", "srt", "vtt")
TASKS = {"transcrever": "transcribe", "traduzir": "translate"}
LANGUAGES = (
    ("auto", "Detectar automaticamente"),
    ("pt", "Português"),
    ("en", "Inglês"),
    ("es", "Espanhol"),
    ("fr", "Francês"),
    ("de", "Alemão"),
    ("it", "Italiano"),
    ("ja", "Japonês"),
    ("zh", "Chinês"),
)
PARAGRAPH_GAP = 1.5  # segundos de pausa que abrem um novo parágrafo no texto


class TranscriptionError(Exception):
    pass


class Cancelled(TranscriptionError):
    pass


@dataclass(frozen=True)
class Result:
    segments: list[tuple[float, float, str]]
    language: str
    duration: float
    device: str


@dataclass
class Status:
    """Atualizado pela thread que acompanha o processo; lido pela interface."""

    stage: str = ""
    fraction: float = 0.0
    segments: list[tuple[float, float, str]] = field(default_factory=list)


def transcribe(
    source: Path,
    model: Path,
    *,
    ffmpeg: str,
    device: str = "cpu",
    compute_type: str = "int8",
    language: str = "",
    task: str = "transcribe",
    cpu_fallback: bool = False,
    cuda_dirs: tuple[Path, ...] = (),
    status: Status | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] = worker.run,
) -> Result:
    """Roda a transcrição num processo separado. Bloqueia: chame fora da thread da interface."""
    options = {
        "source": str(source),
        "model": str(model),
        "ffmpeg": ffmpeg,
        "device": device,
        "compute_type": compute_type,
        "language": "" if language == "auto" else language,
        "task": task,
        "cpu_fallback": cpu_fallback,
        "cuda_dirs": [str(d) for d in cuda_dirs],
    }
    status = status or Status()
    cancel = cancel or threading.Event()

    def message(kind: str, value: Any) -> None:
        if kind == "stage":
            status.stage = value
        elif kind == "progress":
            status.fraction = value
        elif kind == "segment":
            status.segments.append(value)
        elif kind == "restart":
            status.stage, status.fraction = value, 0.0
            status.segments.clear()

    return Result(**run_process(target, options, message, cancel))


def run_process(
    target: Callable[..., None],
    options: dict[str, Any],
    on_message: Callable[[str, Any], None],
    cancel: threading.Event,
) -> Any:
    """Executa target(fila, options) num processo novo e devolve o valor da mensagem "done"."""
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    process = context.Process(target=target, args=(messages, options), daemon=True)
    if cancel.is_set():
        raise Cancelled("Transcrição cancelada.")
    process.start()
    try:
        ended = False
        while True:
            if cancel.is_set():
                raise Cancelled("Transcrição cancelada.")
            try:
                kind, value = messages.get(timeout=0.2)
            except queue_module.Empty:
                if ended:
                    raise TranscriptionError(
                        f"O processo de transcrição encerrou sem resposta (código "
                        f"{process.exitcode}). Pode ter faltado memória."
                    ) from None
                # Uma última leitura depois do fim: a mensagem pode estar a caminho.
                ended = not process.is_alive()
                continue
            if kind == "done":
                return value
            if kind == "error":
                raise TranscriptionError(value)
            on_message(kind, value)
    finally:
        process.join(timeout=0 if cancel.is_set() else 20)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
        if process.is_alive():
            process.kill()
            process.join()
        messages.close()
        messages.cancel_join_thread()


# -- formatos ----------------------------------------------------------------
def to_text(segments: list[tuple[float, float, str]]) -> str:
    paragraphs: list[list[str]] = []
    previous_end = None
    for start, end, text in segments:
        if previous_end is None or start - previous_end >= PARAGRAPH_GAP:
            paragraphs.append([])
        paragraphs[-1].append(text.strip())
        previous_end = end
    return "\n\n".join(" ".join(p) for p in paragraphs) + ("\n" if paragraphs else "")


def timestamp(seconds: float, separator: str = ",") -> str:
    total = max(0, round(seconds * 1000))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def to_srt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [
        f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text.strip()}\n"
        for index, (start, end, text) in enumerate(segments, 1)
    ]
    return "\n".join(blocks)


def to_vtt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [
        # "-->" dentro da fala quebraria o formato.
        f"{timestamp(start, '.')} --> {timestamp(end, '.')}\n{text.strip().replace('-->', '->')}\n"
        for start, end, text in segments
    ]
    return "WEBVTT\n\n" + "\n".join(blocks)


def render(segments: list[tuple[float, float, str]], fmt: str) -> str:
    writers = {"txt": to_text, "srt": to_srt, "vtt": to_vtt}
    if fmt not in writers:
        raise TranscriptionError(f"Formato desconhecido: {fmt}")
    return writers[fmt](segments)
