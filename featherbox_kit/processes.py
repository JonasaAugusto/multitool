"""Executa trabalho pesado num processo separado, com mensagens e cancelamento, sem Qt.

Usa multiprocessing com "spawn": ``target`` precisa ser uma função de módulo e o programa que chama
precisa da guarda ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import multiprocessing
import queue as queue_module
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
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


# -- várias tarefas ao mesmo tempo ---------------------------------------------
@dataclass(eq=False)
class _Worker:
    process: Any
    connection: Connection
    position: int | None = None  # tarefa em andamento
    asked: int | None = None  # memória que a tarefa disse precisar
    granted: bool = False


def run_pool(
    serve: Callable[[Connection], None],
    tasks: Sequence[Any],
    *,
    workers: int,
    budget: Callable[[], int],
    cancel: threading.Event | None = None,
    done: Callable[[int], None] | None = None,
    discard: Callable[[Any], None] | None = None,
    name: str = "processamento",
) -> list[Any]:
    """Executa as tarefas em até ``workers`` processos e devolve os resultados na ordem delas.

    ``serve(canal)`` roda em cada processo e repete, até receber ``None`` ou o canal fechar: lê uma
    tarefa, responde ``("size", bytes)`` com a memória que ela deve pedir, espera ``"go"`` e
    responde ``("done", valor)`` ou ``("error", texto)``. Quem abre o arquivo da tarefa é só esse
    processo. A soma dos ``bytes`` em andamento não passa de ``budget()``, consultado a cada vez;
    uma tarefa maior que isso ainda passa, sozinha. A vez é dada na ordem das tarefas.

    Cada resultado é o valor ou um ``ProcessError``. Depois do primeiro erro nenhuma tarefa nova
    começa e as que vêm depois dele são interrompidas (ficam ``None``); as anteriores terminam,
    então o primeiro erro, na ordem, é o mesmo de uma tarefa por vez. ``done`` recebe quantas já
    ficaram prontas. ``discard(tarefa)`` é chamado, com o processo já encerrado, para cada tarefa
    que falhou ou foi interrompida: é a hora de apagar o que ela deixou pela metade. Ao cancelar
    (``ProcessCancelled``), ou em qualquer outra saída, nenhum processo sobra. Bloqueia, sem criar
    threads: chame fora da thread da interface.
    """
    cancel = cancel or threading.Event()
    results: list[Any] = [None] * len(tasks)
    limit = max(1, min(workers, len(tasks)))
    context = multiprocessing.get_context("spawn")
    crew: list[_Worker] = []
    upcoming, stop_at, finished, used = 0, len(tasks), 0, 0

    def dismiss(member: _Worker) -> None:
        idle = member.position is None
        _end(member)
        if not idle and discard is not None:
            discard(tasks[member.position])

    def release(member: _Worker) -> None:
        nonlocal used
        if member.granted:
            used -= member.asked or 0
        member.asked, member.granted = None, False

    def fail(member: _Worker, text: str) -> None:
        nonlocal stop_at
        results[member.position] = ProcessError(text)
        stop_at = min(stop_at, member.position)
        for other in [w for w in crew if w.position is not None and w.position > stop_at]:
            release(other)
            crew.remove(other)
            dismiss(other)

    try:
        while True:
            if cancel.is_set():
                raise ProcessCancelled(f"O processo de {name} foi cancelado.")
            while upcoming < stop_at:
                member = next((w for w in crew if w.position is None), None)
                if member is None:
                    if len(crew) >= limit:
                        break
                    member = _start(context, serve)
                    crew.append(member)
                member.position = upcoming
                member.connection.send(tasks[upcoming])
                upcoming += 1
            busy = [w for w in crew if w.position is not None]
            if not busy:
                return results
            queue = [w for w in busy if w.asked is not None and not w.granted]
            for member in sorted(queue, key=lambda w: w.position):
                if used and used + member.asked > budget():
                    break  # na ordem: uma tarefa grande não fica para sempre na fila
                member.granted = True
                used += member.asked
                member.connection.send("go")
            owners = {w.connection: w for w in busy}
            for connection in wait(list(owners), timeout=0.2):
                member = owners[connection]
                if member not in crew:  # interrompido por um erro que chegou na mesma volta
                    continue
                try:
                    kind, value = connection.recv()
                except (EOFError, OSError):
                    member.process.join(timeout=10)
                    code = member.process.exitcode
                    release(member)
                    crew.remove(member)
                    fail(
                        member,
                        f"O processo de {name} encerrou sem resposta (código {code}). "
                        "Pode ter faltado memória.",
                    )
                    dismiss(member)
                    continue
                if kind == "size":
                    member.asked = max(0, value) if isinstance(value, int) else 0
                    continue
                release(member)
                if kind == "done":
                    results[member.position] = value
                    finished += 1
                    if done is not None:
                        done(finished)
                else:
                    fail(member, str(value))
                    if discard is not None:
                        discard(tasks[member.position])
                member.position = None
    finally:
        for member in crew:  # primeiro o aviso a todos, depois a espera de cada um
            _hang_up(member)
        for member in crew:
            dismiss(member)


def _start(context: Any, serve: Callable[[Connection], None]) -> _Worker:
    ours, theirs = context.Pipe()
    process = context.Process(target=serve, args=(theirs,), daemon=True)
    try:
        process.start()
    except BaseException:
        ours.close()
        raise
    finally:
        theirs.close()  # só o processo novo fica com a outra ponta: se ele morrer, a leitura avisa
    end_with_app(process.pid)
    return _Worker(process, ours)


def _hang_up(member: _Worker) -> None:
    if member.connection.closed:
        return
    if member.position is None:
        try:
            member.connection.send(None)
        except (OSError, ValueError):
            pass
    member.connection.close()


def _end(member: _Worker) -> None:
    """Encerra o processo. Quem estava no meio de uma tarefa não é esperado."""
    _hang_up(member)
    process = member.process
    process.join(timeout=10 if member.position is None else 0)
    if process.is_alive():
        process.terminate()
        process.join(timeout=10)
    if process.is_alive():
        process.kill()
        process.join()
