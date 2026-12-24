"""Processo separado do modelo: áudio cru em disco, um bloco por vez, com teto de memória.

O áudio é float32 intercalado, estéreo, a 44,1 kHz. ``run`` é o alvo de ``run_process``, do kit, que
encerra este processo no cancelamento e quando o programa principal termina. Encerrado assim, ele
não tem como apagar o destino incompleto: quem chama usa uma pasta temporária e a apaga.
"""

from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit.download import ModelError
from featherbox_kit.inference import InferenceError, is_out_of_memory, limit_memory

from . import blocks, catalog
from .engine import EngineError

if TYPE_CHECKING:
    from numpy import ndarray

_CHANNELS = 2
_FRAME = _CHANNELS * 4  # bytes de uma amostra dos dois canais, em float32
_NO_MEMORY = "Memória insuficiente para separar a voz. Feche outros programas e tente de novo."


def run(queue: Any, task: dict[str, Any]) -> None:
    """Separa a voz de ``source`` e grava ``destination``, com o mesmo tamanho.

    ``task``: model (``catalog.Model``), path (arquivo do modelo), source, destination, samples (por
    canal) e threads. Mensagens: ("block", (prontos, total)), a partir de zero, e no fim
    ("done", None) ou ("error", texto).
    """
    try:
        _prepare_process(task["model"].memory_limit, task["threads"])
        _process(task, lambda ready, total: queue.put(("block", (ready, total))))
        queue.put(("done", None))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", _explain(error)))


def _prepare_process(memory_limit: int, threads: int) -> None:
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Antes do numpy: ele reserva memória para cada núcleo, e aqui quem calcula é o motor.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    # ``Model.load`` só recebe o caminho: o motor lê daqui quantas threads pode usar.
    os.environ["OMP_NUM_THREADS"] = str(threads)
    limit_memory(memory_limit)


def _explain(error: Exception) -> str:
    if is_out_of_memory(error):
        return _NO_MEMORY
    if isinstance(error, (EngineError, InferenceError, ModelError)):
        return str(error)
    if isinstance(error, OSError):  # sem o caminho do arquivo
        return f"Não foi possível ler ou gravar o áudio: {error.strerror or type(error).__name__}."
    return f"Não foi possível separar a voz ({type(error).__name__})."


def _process(task: dict[str, Any], report: blocks.Report) -> None:
    source, destination, samples = Path(task["source"]), Path(task["destination"]), task["samples"]
    if destination.exists() and source.exists() and destination.samefile(source):
        raise EngineError("A voz separada não pode substituir o áudio extraído.")
    try:
        if source.stat().st_size != samples * _FRAME:
            raise EngineError("O áudio extraído está incompleto. Tente de novo.")
        with destination.open("wb") as stream:
            stream.truncate(samples * _FRAME)  # reserva o espaço: disco cheio aparece já aqui
        model, path = task["model"], Path(task["path"])
        catalog.verify(model, path)
        read, write = _audio_access(source, destination)
        blocks.separate(read, write, samples, model.load(path), report)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _audio_access(source: Path, destination: Path) -> tuple[blocks.Read, blocks.Write]:
    """Leitura em qualquer ponto e escrita em sequência.

    Cada chamada mapeia só o seu trecho: com o arquivo inteiro mapeado, a memória ocupada pelo
    processo cresceria com a duração.
    """
    import numpy as np

    def part(path: Path, mode: str, start: int, count: int) -> ndarray:
        return np.memmap(path, np.dtype("<f4"), mode, start * _FRAME, (count, _CHANNELS))

    written = 0

    def read(start: int, count: int) -> ndarray:
        return np.array(part(source, "r", start, count).T, order="C")

    def write(piece: ndarray) -> None:
        nonlocal written
        part(destination, "r+", written, piece.shape[1])[:] = piece.T
        written += piece.shape[1]

    return read, write
