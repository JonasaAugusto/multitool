"""Executa trabalho pesado num processo separado, com mensagens e cancelamento, sem Qt.

Usa multiprocessing com "spawn": ``target`` precisa ser uma função de módulo e o programa que chama
precisa da guarda ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import multiprocessing
import queue as queue_module
import threading
from collections.abc import Callable
from typing import Any

from .programs import end_with_app


class ProcessError(Exception):
    """O trabalho falhou. A mensagem pode ser mostrada ao usuário."""


class ProcessCancelled(ProcessError):
    """O trabalho foi cancelado por quem chamou."""


def run_process(
    target: Callable[..., None],
    task: Any,
    *,
    on_message: Callable[[str, Any], None] | None = None,
    cancel: threading.Event | None = None,
    name: str = "processamento",
) -> Any:
    """Executa target(fila, task) num processo novo e devolve o valor da mensagem "done".

    ``target`` põe na fila pares (tipo, valor): ``("done", valor)`` termina, ``("error", texto)``
    vira ``ProcessError`` e os demais vão a ``on_message(tipo, valor)``. ``name`` completa
    "O processo de ..." nas mensagens de erro. Bloqueia: chame fora da thread da interface.
    """
    cancel = cancel or threading.Event()
    if cancel.is_set():
        raise ProcessCancelled(f"O processo de {name} foi cancelado.")
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    process = context.Process(target=target, args=(messages, task), daemon=True)
    process.start()
    end_with_app(process.pid)  # daemon=True não basta se o app cair ou for fechado à força
    answered = False
    try:
        ended = False
        while True:
            if cancel.is_set():
                raise ProcessCancelled(f"O processo de {name} foi cancelado.")
            try:
                kind, value = messages.get(timeout=0.2)
            except queue_module.Empty:
                if ended:
                    raise ProcessError(
                        f"O processo de {name} encerrou sem resposta (código "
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
                raise ProcessError(value)
            if on_message is not None:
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
