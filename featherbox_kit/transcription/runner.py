"""Executa a transcrição num processo separado e acompanha o andamento, sem Qt.

``transcribe(source, model_folder, ffmpeg=...)`` devolve um ``Result``. Usa multiprocessing com
"spawn": o programa que chama precisa da guarda ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import multiprocessing
import queue as queue_module
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import worker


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
    answered = False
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
                answered = True
                return value
            if kind == "error":
                answered = True
                raise TranscriptionError(value)
            on_message(kind, value)
    finally:
        # Sem resposta (cancelamento, Ctrl+C ou erro de quem chamou), não há o que esperar.
        process.join(timeout=20 if answered else 0)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
        if process.is_alive():
            process.kill()
            process.join()
        messages.close()
        messages.cancel_join_thread()
