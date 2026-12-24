"""Conversão em outro processo: um arquivo pesado não trava a tela e pode ser interrompido."""

from __future__ import annotations

import signal
import threading
from dataclasses import dataclass, field
from typing import Any

from featherbox_kit.processes import run_process

from . import logic


@dataclass(frozen=True)
class Task:
    data: bytes | str = field(repr=False)  # pode ter senhas
    source: str | None  # None: reconhece pelo conteúdo
    target: str
    read: logic.ReadOptions
    write: logic.WriteOptions


def convert(task: Task, cancel: threading.Event) -> logic.Conversion:
    """Como ``logic.convert``. Bloqueia, e ``cancel`` encerra o processo na hora."""
    result = run_process(run, task, cancel=cancel, name="conversão")
    if isinstance(result, logic.DataError):  # vem inteiro, com linha e coluna
        raise result
    return result


def run(queue: Any, task: Task) -> None:
    """Alvo de ``run_process``."""
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        source = task.source or logic.detect_format("", task.data)
        result = logic.convert(task.data, source, task.target, task.read, task.write)
        queue.put(("done", result))
    except logic.DataError as error:
        queue.put(("done", error))
    except MemoryError:
        queue.put(("error", "Memória insuficiente para converter. Feche outros programas."))
    except Exception as error:  # só o tipo: a mensagem poderia trazer dados do usuário
        queue.put(("error", f"Não foi possível converter ({type(error).__name__})."))
