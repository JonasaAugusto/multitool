"""Processo da separação com motor falso: canais, falhas, memória, andamento e cancelamento."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import multiprocessing
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import replace

import numpy as np
import pytest

from featherbox_kit.download import ModelFile
from featherbox_kit.inference import InferenceError
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from .. import catalog, worker
from ..blocks import count
from ..engine import RATE, Layout
from . import fake_engine

DATA = b"modelo de mentira"
MODEL = catalog.Model(
    id="teste",
    title="Modelo de teste",
    folder="modelo_teste",
    repository="conta/teste",
    revision="0" * 40,
    file=ModelFile("pequeno.onnx", len(DATA), hashlib.sha256(DATA).hexdigest()),
    license_note="Licença de teste.",
    data_note="Sem dados de treino.",
    quality_note="Só para testes.",
    memory_limit=1024**3,
    load=fake_engine.load_same,
)
SECRET = "pasta-secreta"


@pytest.fixture
def here(monkeypatch):
    """Roda no próprio teste: o teto de memória e o Ctrl+C não podem mudar neste processo."""
    monkeypatch.setattr(worker, "_prepare_process", lambda _limit, _threads: None)


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / SECRET
    path.mkdir()
    return path


def noise(samples):
    return np.random.default_rng(5).uniform(-0.9, 0.9, (samples, 2)).astype(np.float32)


def make_task(folder, audio, load=fake_engine.load_same, **changes):
    source, path = folder / "entrada.f32", folder / "pequeno.onnx"
    audio.astype("<f4").tofile(source)
    path.write_bytes(DATA)
    task = {
        "model": replace(MODEL, load=load),
        "path": path,
        "source": source,
        "destination": folder / "voz.f32",
        "samples": len(audio),
        "threads": 2,
    }
    return task | changes


def messages(task):
    received = queue.Queue()
    worker.run(received, task)
    return list(received.queue)


def output(task):
    return np.fromfile(task["destination"], "<f4").reshape(-1, 2)


@pytest.mark.parametrize("samples", [1, 5_000, 100_001])
def test_same_size_and_channels_in_place(here, folder, samples):
    audio = noise(samples)
    task = make_task(folder, audio, fake_engine.load_half)
    received = messages(task)
    total = count(samples, fake_engine.LAYOUT)
    assert received == [("block", (ready, total)) for ready in range(total + 1)] + [("done", None)]
    assert output(task).shape == audio.shape
    np.testing.assert_allclose(output(task), audio * 0.5, rtol=0, atol=1e-6)
    np.testing.assert_array_equal(np.fromfile(task["source"], "<f4").reshape(-1, 2), audio)


def test_empty_audio(here, folder):
    task = make_task(folder, np.zeros((0, 2)))
    assert messages(task) == [("done", None)]
    assert task["destination"].stat().st_size == 0


def failure(task):
    """Texto do erro, que nunca traz caminho nem deixa o destino para trás."""
    kind, text = messages(task)[-1]
    assert kind == "error"
    assert SECRET not in text and "Traceback" not in text
    assert not task["destination"].exists()
    return text


@pytest.mark.parametrize("samples", [999, 1_001])
def test_wrong_size_is_refused(here, folder, samples):
    task = make_task(folder, noise(1_000), samples=samples)
    task["destination"].write_bytes(b"resultado anterior")
    assert failure(task) == "O áudio extraído está incompleto. Tente de novo."


def test_missing_source(here, folder):
    task = make_task(folder, noise(1_000))
    task["source"].unlink()
    task["destination"].write_bytes(b"resultado anterior")
    assert "Não foi possível ler ou gravar o áudio" in failure(task)


def test_source_is_never_the_destination(here, folder):
    task = make_task(folder, noise(1_000))
    before = task["source"].read_bytes()
    [(kind, text)] = messages(task | {"destination": task["source"]})
    assert kind == "error" and "não pode substituir" in text
    assert task["source"].read_bytes() == before


@pytest.mark.parametrize("data, expected", [(b"outro modelo", "corrompido"), (None, "encontrado")])
def test_model_is_checked_before_loading(here, folder, data, expected):
    task = make_task(folder, noise(1_000), lambda _path: pytest.fail("carregou sem conferir"))
    task["path"].unlink()
    if data is not None:
        task["path"].write_bytes(data)
    assert expected in failure(task)


@pytest.mark.parametrize("when", ["ao abrir", "no terceiro bloco"])
@pytest.mark.parametrize(
    "error, expected",
    [
        (MemoryError(), "Feche outros programas"),
        (OSError(errno.ENOSPC, "Disco cheio", f"C:/{SECRET}"), "Disco cheio"),
        (RuntimeError(f"C:/{SECRET}"), "RuntimeError"),
        (InferenceError("O modelo não serve."), "O modelo não serve."),
    ],
)
def test_engine_error(here, folder, when, error, expected):
    class Failing(fake_engine.FakeEngine):
        def vocals(self, block):
            if self.calls == 2:
                raise error
            return super().vocals(block)

    def load(_path):
        if when == "ao abrir":
            raise error
        return Failing((1.0,))

    assert expected in failure(make_task(folder, noise(50_000), load))


def test_engine_explains_its_own_failure(here, folder):
    task = make_task(folder, noise(1_000), fake_engine.load_failing)
    assert failure(task) == "O motor falso falhou de propósito."


def test_real_limit_becomes_a_clear_message(folder):
    """O teto de verdade, num processo de verdade: a reserva falha e o destino é apagado."""
    task = make_task(folder, noise(1_000), load_too_big)
    with pytest.raises(ProcessError, match="Feche outros programas"):
        run_process(worker.run, task)
    assert not task["destination"].exists()


def test_cancel_in_a_slow_block(folder):
    task = make_task(folder, noise(50_000), load_slow)
    cancel = threading.Event()
    asked = []

    def on_message(kind, value):
        if value[0] == 1:  # o segundo bloco, que demora um minuto, já começou
            asked.append(time.monotonic())
            cancel.set()

    with pytest.raises(ProcessCancelled):
        run_process(worker.run, task, on_message=on_message, cancel=cancel)
    assert time.monotonic() - asked[0] < 2
    assert multiprocessing.active_children() == []
    task["destination"].unlink()  # no Windows, só dá certo se ninguém mais usa o arquivo


def test_separate_process(folder):
    audio = noise(30_000)
    task = make_task(folder, audio)
    received = []
    run_process(worker.run, task, on_message=lambda *message: received.append(message))
    total = count(30_000, fake_engine.LAYOUT)
    assert received == [("block", (ready, total)) for ready in range(total + 1)]
    np.testing.assert_allclose(output(task), audio, rtol=0, atol=1e-6)


def test_limit_and_threads_come_before_numpy():
    """O numpy reserva memória ao ser importado: o teto e as variáveis vêm antes."""
    code = (
        "import os, sys\n"
        f"import {worker.__name__} as worker\n"
        "worker.limit_memory = lambda limit: print(\n"
        "    limit, 'numpy' in sys.modules,\n"
        "    os.environ['OPENBLAS_NUM_THREADS'], os.environ['OMP_NUM_THREADS'],\n"
        ")\n"
        "worker._prepare_process(123, 5)\n"
    )
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert done.stdout.split() == ["123", "False", "1", "5"], done.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="mede pela API do Windows")
def test_memory_does_not_grow_with_the_duration(folder):
    """10 minutos usam a mesma memória que 1 minuto, com folga de 30 MB."""
    minute = noise(60 * RATE)
    peaks = {}
    for minutes in (1, 10):
        task = make_task(folder, minute, load_long_blocks, samples=len(minute) * minutes)
        with task["source"].open("ab") as stream:
            for _ in range(minutes - 1):
                minute.tofile(stream)
        received = {}
        run_process(measured_run, task, on_message=received.__setitem__)
        peaks[minutes] = received["peak"]
        assert task["destination"].stat().st_size == task["source"].stat().st_size
    in_use, reserved = (long - short for short, long in zip(peaks[1], peaks[10], strict=True))
    print(f"picos em MB: { {key: [v / 1e6 for v in value] for key, value in peaks.items()} }")
    assert in_use < 30e6 and reserved < 30e6


# -- usados no processo separado ----------------------------------------------
def load_long_blocks(path):
    engine = fake_engine.load_varying(path)
    engine.layout = Layout(segment=200_000, step=100_000, fade=20_000, normalize=True)
    return engine


def load_too_big(_path):
    np.zeros(2 * MODEL.memory_limit, np.uint8)
    pytest.fail("o teto não valeu")


def load_slow(_path):
    class Slow(fake_engine.FakeEngine):
        def vocals(self, block):
            if self.calls == 1:
                time.sleep(60)
            return super().vocals(block)

    return Slow((1.0,))


def measured_run(messages, task):
    """Como worker.run, e manda antes do fim o pico de memória em uso e reservada."""

    class Relay:
        def put(self, message):
            if message[0] == "done":
                messages.put(("peak", memory_peaks()))
            messages.put(message)

    worker.run(Relay(), task)


def memory_peaks():
    class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [
            ("size", ctypes.c_uint32),
            ("faults", ctypes.c_uint32),
            ("peak_in_use", ctypes.c_size_t),
            ("others", ctypes.c_size_t * 6),
            ("peak_reserved", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    query = kernel.K32GetProcessMemoryInfo
    query.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    counters = Counters(size=ctypes.sizeof(Counters))
    assert query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.size)
    return counters.peak_in_use, counters.peak_reserved
