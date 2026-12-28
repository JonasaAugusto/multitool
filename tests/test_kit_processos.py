"""Trabalho em processo separado do kit, com processos de verdade."""

from __future__ import annotations

import multiprocessing
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from featherbox_kit import processes
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_pool, run_process


def counting_worker(queue, task):
    for number in range(task["total"]):
        queue.put(("progress", number))
    queue.put(("stage", "fim"))
    queue.put(("done", {"pid": os.getpid()}))


def failing_worker(queue, task):
    queue.put(("error", f"{task} não abriu."))


def talking_worker(queue, task):
    queue.put(("stage", "começou"))
    time.sleep(60)


def dying_worker(queue, task):
    os._exit(3)


def doubling_server(connection):
    """Dobra o número; "erro" falha, "morre" derruba o processo e "dorme" não termina."""
    while (task := connection.recv()) is not None:
        connection.send(("size", task.get("bytes", 1)))
        if connection.recv() != "go":
            return
        if task["value"] == "morre":
            os._exit(5)
        if task["value"] == "dorme":
            time.sleep(60)
        if task["value"] == "erro":
            connection.send(("error", "Não deu."))
        else:
            time.sleep(task.get("wait", 0))
            connection.send(("done", (task["value"] * 2, os.getpid())))


@pytest.fixture(autouse=True)
def no_child_left():
    yield
    assert not multiprocessing.active_children()


def test_returns_the_value_and_forwards_messages_in_order():
    seen = []
    value = run_process(
        counting_worker, {"total": 3}, on_message=lambda kind, value: seen.append((kind, value))
    )
    assert value["pid"] != os.getpid()
    assert seen == [("progress", 0), ("progress", 1), ("progress", 2), ("stage", "fim")]


def test_messages_are_optional():
    assert run_process(counting_worker, {"total": 1})["pid"]


def test_error_of_the_child():
    with pytest.raises(ProcessError, match="^foto.png não abriu.$") as caught:
        run_process(failing_worker, "foto.png")
    assert not isinstance(caught.value, ProcessCancelled)


def test_child_that_dies_without_answering():
    with pytest.raises(ProcessError, match=r"processo de leitura .*código 3"):
        run_process(dying_worker, None, name="leitura")


def test_already_cancelled_starts_nothing(monkeypatch):
    monkeypatch.setattr(multiprocessing, "get_context", lambda *_: pytest.fail("abriu processo"))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProcessCancelled, match="processo de leitura foi cancelado"):
        run_process(talking_worker, None, cancel=cancel, name="leitura")


@pytest.mark.parametrize("error", [None, KeyboardInterrupt, ValueError])
def test_stops_at_once(error):
    """Cancelamento, Ctrl+C e erro em on_message não esperam o filho terminar."""
    cancel, stopped = threading.Event(), []

    def interrupt(kind, value):
        stopped.append(time.monotonic())
        if error is not None:
            raise error
        cancel.set()

    with pytest.raises(error or ProcessCancelled):
        run_process(talking_worker, None, on_message=interrupt, cancel=cancel)
    assert time.monotonic() - stopped[0] < 2


# App cujo processo separado executa um programa; os dois avisam o número do processo.
APP = """
import os, sys
from featherbox_kit.processes import run_process
from featherbox_kit.programs import run_program

def work(queue, code):
    queue.put(("pid", os.getpid()))
    run_program([sys.executable, "-c", code], on_line=lambda line: queue.put(("pid", line)))

if __name__ == "__main__":
    run_process(work, sys.argv[1], on_message=lambda kind, value: print(value, flush=True))
"""
SPEAKER = "import os, sys, time; print(os.getpid(), file=sys.stderr, flush=True); time.sleep(60)"


def is_running(pid: int) -> bool:
    command = ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"]
    return f'"{pid}"'.encode() in subprocess.run(command, capture_output=True).stdout


@pytest.mark.skipif(os.name != "nt", reason="a proteção usa um recurso do Windows")
def test_nothing_outlives_a_crashed_app(tmp_path):
    script = tmp_path / "app.py"
    script.write_text(APP, "utf-8")
    env = {**os.environ, "PYTHONPATH": str(Path(processes.__file__).parents[1])}
    command = [sys.executable, str(script), SPEAKER]
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE) as app:
        pids = [int(app.stdout.readline()) for _ in range(2)]
        assert all(map(is_running, pids))
        app.kill()
    limit = time.monotonic() + 5
    while (alive := [pid for pid in pids if is_running(pid)]) and time.monotonic() < limit:
        time.sleep(0.1)
    for pid in alive:
        os.kill(pid, signal.SIGTERM)
    assert not alive


# -- várias tarefas ao mesmo tempo ---------------------------------------------
def pool(values, **options):
    options = {"workers": 3, "budget": lambda: 10} | options
    return run_pool(doubling_server, [{"value": value} for value in values], **options)


def test_pool_answers_in_order_from_other_processes():
    ready = []
    results = pool(range(7), done=ready.append)
    assert [value for value, _ in results] == [0, 2, 4, 6, 8, 10, 12]
    assert 1 < len({pid for _, pid in results}) <= 3 and os.getpid() not in {p for _, p in results}
    assert ready == [1, 2, 3, 4, 5, 6, 7]


def test_pool_budget_limits_what_runs_together_and_a_large_task_passes_alone():
    tasks = [{"value": n, "bytes": 30 if n == 2 else 6, "wait": 0.2} for n in range(5)]
    started = time.perf_counter()
    results = run_pool(doubling_server, tasks, workers=5, budget=lambda: 10)
    assert [value for value, _ in results] == [0, 2, 4, 6, 8]
    assert time.perf_counter() - started >= 5 * 0.2  # 6 + 6 já passa de 10: uma por vez


def test_pool_first_error_in_order_stops_what_comes_later():
    discarded = []
    results = pool([1, 2, "erro", 4, "erro", 6, 7, 8], workers=2, discard=discarded.append)
    assert [value for value, _ in results[:2]] == [2, 4]
    assert isinstance(results[2], ProcessError) and str(results[2]) == "Não deu."
    assert results[5:] == [None, None, None]
    assert {"value": "erro"} in discarded


def test_pool_explains_a_child_that_dies():
    results = pool([1, "morre"], name="teste")
    assert results[0][0] == 2
    assert "O processo de teste encerrou sem resposta (código 5)" in str(results[1])


def test_pool_cancel_leaves_no_process_and_no_thread():
    cancel, discarded = threading.Event(), []
    threads = set(threading.enumerate())
    timer = threading.Timer(1.5, cancel.set)
    timer.start()
    started = time.perf_counter()
    with pytest.raises(ProcessCancelled, match="^O processo de teste foi cancelado.$"):
        pool(["dorme"] * 4, cancel=cancel, discard=discarded.append, name="teste")
    timer.join()
    assert time.perf_counter() - started < 15
    assert not multiprocessing.active_children()
    assert set(threading.enumerate()) == threads
    assert len(discarded) == 3  # as três que estavam em andamento


def test_pool_already_cancelled_starts_nothing(monkeypatch):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(processes, "_start", lambda *args: pytest.fail("abriu um processo"))
    with pytest.raises(ProcessCancelled):
        pool([1, 2], cancel=cancel)
