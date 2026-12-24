"""Processo separado do modelo: decodifica, amplia e grava, com teto de memória.

``run`` é o alvo de ``run_process``, do kit, que encerra este processo no cancelamento e quando o
programa principal termina.
"""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit.download import ModelError
from featherbox_kit.inference import (
    InferenceError,
    default_threads,
    is_out_of_memory,
    limit_memory,
    open_session,
)

from . import images, model, tiles

if TYPE_CHECKING:
    from numpy import ndarray

MEMORY_LIMIT = 4 * 1024**3
NO_MEMORY = "Faltou memória para ampliar. Feche outros programas ou use 2x em vez de 4x."
_EXPECTED = (images.UpscaleError, InferenceError, ModelError, tiles.NetworkError)


def run(queue: Any, task: dict[str, Any]) -> None:
    """Amplia ``source`` e grava ``destination``, com o formato da extensão.

    ``task``: source, destination, model (arquivo ONNX), quality e factor.
    Mensagens: ("stage", texto), ("progress", (fração, segundos restantes ou None)),
    ("done", (largura, altura, avisos)) ou ("error", texto).
    """
    _prepare_process()
    try:
        queue.put(("done", _process(task, lambda kind, value: queue.put((kind, value)))))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", _explain(error)))


def _prepare_process() -> None:
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Antes do numpy: ele reserva memória para cada núcleo, e aqui só faz contas simples.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    limit_memory(MEMORY_LIMIT)


def _explain(error: Exception) -> str:
    if is_out_of_memory(error):
        return NO_MEMORY
    if isinstance(error, _EXPECTED):
        return str(error)
    if isinstance(error, OSError):  # sem o caminho do arquivo
        reason = error.strerror or type(error).__name__
        return f"Não foi possível gravar a imagem ampliada: {reason}."
    return f"Não foi possível ampliar a imagem ({type(error).__name__})."


def _process(task: dict[str, Any], report: Callable[[str, Any], None]) -> tuple:
    chosen = model.MODELS[task["quality"]]
    path, destination = Path(task["model"]), Path(task["destination"])
    report("stage", "Conferindo o modelo…")
    model.verify(path, task["quality"])
    original = images.load(Path(task["source"]))
    report("stage", "Ampliando…")
    color = tiles.upscale(
        original.color,
        _load(path),
        task["factor"],
        tile=chosen.tile,
        overlap=chosen.overlap,
        report=lambda *values: report("progress", values),
    )
    report("stage", "Gravando…")
    notes = images.save(destination, color, original)
    height, width = color.shape[:2]
    return width, height, original.notes + notes


def _load(path: Path) -> tiles.Network:
    session = open_session(path, threads=default_threads())
    name = session.get_inputs()[0].name

    def network(piece: ndarray) -> ndarray:
        return session.run(None, {name: piece})[0]

    return network
