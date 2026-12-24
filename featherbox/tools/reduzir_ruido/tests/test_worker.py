"""Processo do modelo com um passo falso: canais, erros, memória, andamento e cancelamento."""

from __future__ import annotations

import errno
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque

import numpy as np
import pytest

from featherbox_kit.inference import InferenceError
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from .. import dsp, worker


def inverted(_path):
    past = deque([np.zeros((1, 1, dsp.BINS, 2), np.float32)] * (dsp.DELAY // dsp.HOP))

    def step(spec, state):
        past.append(-spec)
        return past.popleft(), state

    return step, np.zeros(1)


@pytest.fixture
def fake(monkeypatch):
    """Roda no próprio teste: o teto de memória e o Ctrl+C não podem mudar neste processo."""
    monkeypatch.setattr(worker, "_prepare_process", lambda: None)
    monkeypatch.setattr(worker.model, "verify", lambda _path: None)
    monkeypatch.setattr(worker, "_load", inverted)
    return monkeypatch


def make_task(folder, audio, **changes):
    source = folder / "entrada.f32"
    audio.astype("<f4").tofile(source)
    samples, channels = audio.shape
    task = {
        "model": folder / "modelo.onnx",
        "source": source,
        "destination": folder / "saida.f32",
        "channels": channels,
        "samples": samples,
        "threads": 4,
    }
    return task | changes


def messages(task):
    received = queue.Queue()
    worker.run(received, task)
    return list(received.queue)


def noise(samples, channels):
    return np.random.default_rng(2).uniform(-0.9, 0.9, (samples, channels)).astype(np.float32)


@pytest.mark.parametrize("channels, threads", [(1, 4), (2, 1), (2, 4), (6, 4)])
def test_each_channel_in_its_place(fake, tmp_path, channels, threads):
    audio = noise(100_001, channels)
    task = make_task(tmp_path, audio, threads=threads)
    received = messages(task)
    assert received[-1] == ("done", None)
    result = np.fromfile(task["destination"], "<f4").reshape(-1, channels)
    assert result.shape == audio.shape
    np.testing.assert_allclose(result, -audio, atol=1e-4)
    np.testing.assert_array_equal(np.fromfile(task["source"], "<f4").reshape(-1, channels), audio)
    progress = [value for kind, value in received if kind == "progress"]
    assert progress == sorted(progress) and progress[-1] == pytest.approx(1)


def test_silent_channel_stays_silent(fake, tmp_path):
    audio = noise(60_000, 2)
    audio[:, 1] = 0
    task = make_task(tmp_path, audio)
    assert messages(task)[-1] == ("done", None)
    result = np.fromfile(task["destination"], "<f4").reshape(-1, 2)
    assert np.abs(result[:, 1]).max() == 0


def test_empty_audio(fake, tmp_path):
    task = make_task(tmp_path, np.zeros((0, 2)))
    assert messages(task) == [("done", None)]
    assert task["destination"].stat().st_size == 0


@pytest.mark.parametrize("samples", [999, 1_001])
def test_wrong_size_is_refused(fake, tmp_path, samples):
    task = make_task(tmp_path, noise(1_000, 2), samples=samples)
    assert messages(task) == [("error", "O áudio extraído está incompleto. Tente de novo.")]
    assert not task["destination"].exists()


def test_source_is_never_the_destination(fake, tmp_path):
    task = make_task(tmp_path, noise(1_000, 1))
    before = task["source"].read_bytes()
    [(kind, _)] = messages(task | {"destination": task["source"]})
    assert kind == "error"
    assert task["source"].read_bytes() == before


@pytest.mark.parametrize(
    "error, expected",
    [
        (MemoryError(), "Feche outros programas"),
        (OSError(errno.ENOSPC, "Disco cheio", "C:/segredo"), "Disco cheio"),
        (RuntimeError("C:/segredo"), "RuntimeError"),
        (InferenceError("O modelo não serve."), "O modelo não serve."),
    ],
)
def test_failure_in_one_channel(fake, tmp_path, error, expected):
    def failing(_path):
        def step(_spec, _state):
            raise error

        return step, np.zeros(1)

    fake.setattr(worker, "_load", failing)
    task = make_task(tmp_path, noise(100_000, 6))
    [(kind, text)] = messages(task)
    assert kind == "error" and expected in text
    assert "segredo" not in text and "Traceback" not in text
    assert not task["destination"].exists()


def test_model_is_checked_before_loading(monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "_prepare_process", lambda: None)
    monkeypatch.setattr(worker, "_load", lambda _path: pytest.fail("carregou sem conferir"))
    task = make_task(tmp_path, noise(1_000, 1))
    task["model"].write_bytes(b"outro modelo")
    [(kind, text)] = messages(task)
    assert kind == "error" and "corrompido" in text
    assert not task["destination"].exists()


def test_limit_comes_before_numpy():
    """O numpy reserva memória ao ser importado: o teto e o OPENBLAS_NUM_THREADS vêm antes."""
    code = (
        "import os, sys\n"
        f"import {worker.__name__} as worker\n"
        "worker.limit_memory = lambda limit: print(\n"
        "    limit, 'numpy' in sys.modules, os.environ['OPENBLAS_NUM_THREADS']\n"
        ")\n"
        "worker._prepare_process()\n"
    )
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert done.stdout.split() == [str(2 * 1024**3), "False", "1"], done.stderr


def test_separate_process_reports_the_error(tmp_path):
    task = make_task(tmp_path, noise(1_000, 1))
    with pytest.raises(ProcessError, match="não foi encontrado"):
        run_process(worker.run, task)


def test_cancel_ends_the_process(tmp_path):
    task = make_task(tmp_path, noise(48_000 * 60, 2))
    cancel = threading.Event()
    pids = []

    def on_message(kind, value):
        if kind == "pid":
            pids.append(value)
        else:
            cancel.set()

    started = time.monotonic()
    with pytest.raises(ProcessCancelled):
        run_process(slow_run, task, on_message=on_message, cancel=cancel)
    assert time.monotonic() - started < 30
    task["destination"].unlink()  # no Windows, só dá certo se ninguém mais usa o arquivo
    assert pids and pids[0] != os.getpid()


# -- alvo do processo separado ----------------------------------------------
def slow_run(messages, task):
    def slow(path):
        step, state = inverted(path)

        def wait(spec, state):
            time.sleep(0.01)
            return step(spec, state)

        return wait, state

    worker.model.verify = lambda _path: None
    worker._load = slow
    messages.put(("pid", os.getpid()))
    worker.run(messages, task)
