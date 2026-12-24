import threading
import time

import pytest

from featherbox_kit.processes import ProcessCancelled

from .. import logic, worker


def task(data, source, target):
    return worker.Task(data, source, target, logic.ReadOptions(), logic.WriteOptions())


def test_result_and_error_cross_the_process_whole():
    result = worker.convert(task(b'{"a": null}', None, "toml"), threading.Event())
    assert result == logic.convert(b'{"a": null}', "json", "toml") and result.has_loss
    with pytest.raises(logic.DataError) as caught:
        worker.convert(task('{\n  "a": }', "json", "yaml"), threading.Event())
    assert (caught.value.line, caught.value.column) == (2, 8)
    assert str(caught.value).count("linha 2") == 1


def test_cancel_stops_a_heavy_conversion():
    data = "[" + ",".join(['"0123"'] * 199_000) + "]"
    cancel, errors = threading.Event(), []

    def work():
        try:
            worker.convert(task(data, "json", "yaml"), cancel)
        except ProcessCancelled as error:
            errors.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(1)
    start = time.monotonic()
    cancel.set()
    thread.join(30)
    assert errors and time.monotonic() - start < 10


def test_unexpected_error_shows_only_the_type(monkeypatch):
    def broken(*_):
        raise KeyError("senha-secreta")

    class Queue(list):
        put = list.append

    monkeypatch.setattr(logic, "convert", broken)
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    queue = Queue()
    worker.run(queue, task("{}", "json", "yaml"))
    assert queue == [("error", "Não foi possível converter (KeyError).")]
    assert "segredo" not in repr(task("segredo", "json", "yaml"))
