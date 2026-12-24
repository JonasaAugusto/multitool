"""Processo separado do modelo: áudio cru em disco, um canal por vez, com teto de memória.

O áudio é float32 intercalado a 48 kHz. ``run`` é o alvo de ``run_process``, do kit, que encerra
este processo no cancelamento e quando o programa principal termina.
"""

from __future__ import annotations

import os
import signal
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit.download import ModelError
from featherbox_kit.inference import InferenceError, is_out_of_memory, limit_memory, open_session

from . import dsp, model

if TYPE_CHECKING:
    from numpy import ndarray

MEMORY_LIMIT = 2 * 1024**3
MAX_THREADS = 4
_SAMPLE = 4  # bytes de um float32
_NO_MEMORY = "Memória insuficiente para reduzir o ruído. Feche outros programas e tente de novo."


class AudioError(Exception):
    """O áudio cru não serve. A mensagem pode ser mostrada ao usuário."""


def run(queue: Any, task: dict[str, Any]) -> None:
    """Trata ``source`` e grava ``destination``, com o mesmo tamanho.

    ``task``: model (arquivo ONNX), source, destination, channels, samples (por canal) e threads.
    Mensagens: ("progress", fração), ("done", None) ou ("error", texto).
    """
    _prepare_process()
    try:
        _process(task, lambda fraction: queue.put(("progress", fraction)))
        queue.put(("done", None))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", _explain(error)))


def _prepare_process() -> None:
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Antes do numpy: ele reserva memória para cada núcleo, e aqui as threads são por canal.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    limit_memory(MEMORY_LIMIT)


def _explain(error: Exception) -> str:
    if is_out_of_memory(error):
        return _NO_MEMORY
    if isinstance(error, (AudioError, InferenceError, ModelError)):
        return str(error)
    if isinstance(error, OSError):  # sem o caminho do arquivo
        return f"Não foi possível ler ou gravar o áudio: {error.strerror or type(error).__name__}."
    return f"Não foi possível reduzir o ruído ({type(error).__name__})."


def _process(task: dict[str, Any], report: Callable[[float], None]) -> None:
    source, destination = Path(task["source"]), Path(task["destination"])
    channels, samples = task["channels"], task["samples"]
    if channels < 1 or samples < 0:
        raise AudioError("O áudio extraído não tem canais ou duração válidos.")
    size = samples * channels * _SAMPLE
    if source.stat().st_size != size:
        raise AudioError("O áudio extraído está incompleto. Tente de novo.")
    if destination.exists() and destination.samefile(source):
        raise AudioError("O áudio tratado não pode substituir o áudio extraído.")
    path = Path(task["model"])
    model.verify(path)
    try:
        with destination.open("wb") as stream:
            stream.truncate(size)  # reserva o espaço: disco cheio aparece já aqui
        _treat_channels(path, source, destination, channels, samples, task["threads"], report)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _treat_channels(path, source, destination, channels, samples, threads, report) -> None:
    fractions = [0.0] * channels
    reported = 0.0
    lock = threading.Lock()
    failed = threading.Event()

    def treat(channel: int) -> None:
        if failed.is_set():
            return

        def follow(fraction: float) -> None:
            nonlocal reported
            if failed.is_set():
                raise _Stopped
            with lock:  # a fila recebe na ordem: o andamento só cresce
                fractions[channel] = fraction
                overall = sum(fractions) / channels
                if overall >= min(1.0, reported + 0.001):
                    reported = overall
                    report(overall)

        try:
            step, state = _load(path)
            read, write = _channel_access(source, destination, channel, channels)
            dsp.enhance(read, write, samples, step, state, follow)
        except BaseException:
            failed.set()  # os outros canais param no próximo bloco
            raise

    workers = max(1, min(MAX_THREADS, channels, threads))
    with ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(treat, channel) for channel in range(channels)]
    errors = [error for job in jobs if (error := job.exception()) is not None]
    for error in errors:
        if not isinstance(error, _Stopped):
            raise error


class _Stopped(Exception):
    """Outro canal falhou."""


def _channel_access(source: Path, destination: Path, channel: int, channels: int):
    """Leitura e escrita sequenciais de um canal.

    Cada bloco mapeia só o seu trecho: com o arquivo inteiro mapeado, a memória ocupada pelo
    processo cresceria com a duração.
    """
    import numpy as np

    def part(path: Path, mode: str, start: int, count: int) -> ndarray:
        offset = start * channels * _SAMPLE
        return np.memmap(path, np.dtype("<f4"), mode, offset, (count, channels))

    position = {"read": 0, "write": 0}

    def read(count: int) -> ndarray:
        start = position["read"]
        position["read"] += count
        return np.array(part(source, "r", start, count)[:, channel])

    def write(piece: ndarray) -> None:
        start = position["write"]
        position["write"] += piece.size
        part(destination, "r+", start, piece.size)[:, channel] = piece

    return read, write


def _load(path: Path) -> tuple[dsp.Step, ndarray]:
    """Sessão de uma thread e estado inicial, que vem nos metadados do modelo."""
    import numpy as np

    session = open_session(path, threads=1)
    try:
        metadata = session.get_modelmeta().custom_metadata_map
        start = np.array(
            [
                float(value)
                for key in ("erb_norm_init", "spec_norm_init")
                for value in metadata[key].split(",")
            ],
            np.float32,
        )
        state = np.zeros(int(metadata["state_size"]), np.float32)
        state[: start.size] = start
    except (KeyError, ValueError) as error:
        raise InferenceError("O modelo de redução de ruído não é compatível.") from error
    inputs = [item.name for item in session.get_inputs()]
    outputs = [item.name for item in session.get_outputs()]

    def step(spec: ndarray, state: ndarray) -> tuple[ndarray, ndarray]:
        treated, state = session.run(outputs, {inputs[0]: spec, inputs[1]: state})
        return treated, state

    return step, state
