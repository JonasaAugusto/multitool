"""Trabalho em processo separado do kit, com processos de verdade."""

from __future__ import annotations

import multiprocessing
import os
import threading
import time

import pytest

from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process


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
