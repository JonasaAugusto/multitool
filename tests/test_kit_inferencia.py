"""Modelos ONNX no kit, com um modelo pequeno que já vem no pacote rapidocr: nada é baixado."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import inference
from featherbox_kit.inference import (
    InferenceError,
    available_memory,
    default_threads,
    is_out_of_memory,
    limit_memory,
    open_session,
)
from featherbox_kit.processes import ProcessError, run_process

# Sem importar o OCR do kit: ele traz o numpy, e os processos filhos carregam este arquivo.
MODEL = Path(importlib.util.find_spec("rapidocr").origin).parent / "models"
MODEL /= "ch_ppocr_mobile_v2.0_cls_mobile.onnx"
MB = 2**20


def test_import_does_not_load_the_heavy_packages():
    code = (
        "import sys, featherbox_kit.inference\n"
        "assert not {'onnxruntime', 'numpy'} & set(sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


def test_session_runs_only_on_the_cpu_and_without_arena():
    session = open_session(MODEL, threads=2)
    assert session.get_providers() == ["CPUExecutionProvider"]
    options = session.get_session_options()
    assert options.enable_cpu_mem_arena is False
    assert (options.intra_op_num_threads, options.inter_op_num_threads) == (2, 1)


def test_session_turns_telemetry_off(monkeypatch):
    import onnxruntime

    calls = []
    monkeypatch.setattr(onnxruntime, "disable_telemetry_events", lambda: calls.append(1))
    open_session(MODEL, threads=1)
    assert calls == [1]


@pytest.mark.parametrize("content", [None, b"", os.urandom(4096)], ids=["ausente", "vazio", "lixo"])
def test_unusable_model_is_explained_without_the_path(tmp_path, content):
    file = tmp_path / "modelo ação.onnx"
    if content is not None:
        file.write_bytes(content)
    with pytest.raises(InferenceError, match="O modelo modelo ação.onnx") as caught:
        open_session(file, threads=1)
    assert str(tmp_path) not in str(caught.value)
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def test_folder_is_not_accepted_as_model(tmp_path):
    with pytest.raises(InferenceError, match="não foi encontrado"):
        open_session(tmp_path, threads=1)


@pytest.mark.parametrize(("cores", "expected"), [(None, 1), (1, 1), (2, 1), (8, 7), (64, 8)])
def test_default_threads_leave_a_core_free(monkeypatch, cores, expected):
    monkeypatch.setattr(inference.os, "cpu_count", lambda: cores)
    assert default_threads() == expected


# -- memória -----------------------------------------------------------------
def test_available_memory_is_part_of_the_physical_memory():
    free = available_memory()
    assert free is not None
    if sys.platform == "win32":
        status = inference._MemoryStatus(size=64)
        assert inference.ctypes.windll.kernel32.GlobalMemoryStatusEx(inference.ctypes.byref(status))
        total = status.total
    else:
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    assert 0 < free < total


def test_available_memory_is_none_when_the_system_does_not_tell(monkeypatch):
    def unknown(name):
        raise ValueError("unrecognized configuration name")

    monkeypatch.setattr(inference.sys, "platform", "darwin")
    monkeypatch.setattr(inference.os, "sysconf", unknown, raising=False)
    assert available_memory() is None


@pytest.mark.parametrize(
    "text",
    [
        "RUNTIME_EXCEPTION : Non-zero status code returned while running Conv node. bad allocation",
        "std::bad_alloc",
        "BFCArena::AllocateRawInternal Failed to allocate memory for requested buffer of size 9",
    ],
)
def test_out_of_memory_of_onnxruntime_is_recognized(text):
    from onnxruntime.capi.onnxruntime_pybind11_state import RuntimeException

    assert is_out_of_memory(RuntimeException(text))


def test_other_errors_are_not_out_of_memory():
    from onnxruntime.capi.onnxruntime_pybind11_state import InvalidArgument

    assert is_out_of_memory(MemoryError())
    others = (InvalidArgument("Invalid rank for input: x"), ValueError("bad allocation"), OSError())
    assert not any(is_out_of_memory(error) for error in others)


@pytest.mark.parametrize("kind", ["Fail", "MemoryError"])
def test_lack_of_memory_when_opening_is_not_a_corrupted_model(monkeypatch, kind):
    import onnxruntime
    from onnxruntime.capi import onnxruntime_pybind11_state as state

    def no_memory(*_args, **_kwargs):
        raise MemoryError if kind == "MemoryError" else state.Fail(f"{MODEL} failed:bad allocation")

    monkeypatch.setattr(onnxruntime, "InferenceSession", no_memory)
    with pytest.raises(InferenceError, match="Faltou memória") as caught:
        open_session(MODEL, threads=1)
    assert is_out_of_memory(caught.value)
    assert str(MODEL.parent) not in str(caught.value)


# -- teto, sempre num processo filho: no processo dos testes ele não sairia mais ---------------
def reserving_worker(queue, task):
    if not limit_memory(task["limit"]):
        queue.put(("error", "sem suporte a teto de memória"))
        return
    try:
        bytearray(task["size"])
        outcome = "reservou"
    except MemoryError:
        outcome = "MemoryError"
    bytearray(10 * MB)  # depois da falha, o processo continua útil
    queue.put(("done", {"outcome": outcome, "pid": os.getpid()}))


def careless_worker(queue, task):
    sys.stderr = open(os.devnull, "w")  # noqa: SIM115 - só cala o erro esperado
    if limit_memory(task["limit"]):
        bytearray(task["size"])
    queue.put(("done", "reservou"))


def model_worker(queue, task):
    os.environ["OPENBLAS_NUM_THREADS"] = "1"  # o que o numpy reserva não depende da máquina
    assert limit_memory(task["limit"])
    import numpy

    session = open_session(MODEL, threads=1)

    def run(side):
        try:
            session.run(None, {"x": numpy.zeros((1, 3, side, side), numpy.float32)})
            return "ok"
        except Exception as error:
            return (type(error).__name__, is_out_of_memory(error))

    queue.put(("done", [run(side) for side in task["sides"]]))


@pytest.mark.parametrize(("size", "outcome"), [(1024 * MB, "MemoryError"), (100 * MB, "reservou")])
def test_limit_stops_only_the_large_request_of_the_child(size, outcome):
    result = run_process(reserving_worker, {"limit": 400 * MB, "size": size})
    assert result["outcome"] == outcome
    assert result["pid"] != os.getpid()
    assert len(bytearray(450 * MB)) == 450 * MB  # o teto do filho não vale para quem o abriu


def test_child_that_dies_for_lack_of_memory_becomes_a_clear_error():
    with pytest.raises(ProcessError, match="processo de teste encerrou.*Pode ter faltado memória"):
        run_process(careless_worker, {"limit": 200 * MB, "size": 1024 * MB}, name="teste")


def test_large_inference_fails_and_the_session_still_works():
    small, large, again = run_process(model_worker, {"limit": 300 * MB, "sides": [64, 3000, 64]})
    assert (small, again) == ("ok", "ok")
    assert large != "ok" and large[1], large


@pytest.mark.skipif(sys.platform != "win32", reason="o texto do erro é do Windows")
def test_library_that_does_not_fit_in_the_limit_is_out_of_memory():
    reason = inference.ctypes.FormatError(1455)
    assert is_out_of_memory(ImportError(f"DLL load failed while importing x: {reason}"))
    assert not is_out_of_memory(ImportError("DLL load failed while importing x: outro motivo"))


def test_missing_package_is_not_reported_as_a_bad_model(monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(ImportError):
        open_session(MODEL, threads=1)


def _fake_resource(hard, calls, error=None):
    def setrlimit(_kind, limits):
        if error:
            raise error
        calls.append(limits)

    return SimpleNamespace(
        RLIMIT_AS=9, RLIM_INFINITY=-1, getrlimit=lambda _kind: (-1, hard), setrlimit=setrlimit
    )


@pytest.mark.parametrize(("hard", "expected"), [(-1, 400), (300, 300), (500, 400)])
def test_limit_outside_windows_uses_setrlimit(monkeypatch, hard, expected):
    calls = []
    monkeypatch.setattr(inference.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "resource", _fake_resource(hard, calls))
    assert limit_memory(400) is True
    assert calls == [(expected, expected)]


@pytest.mark.parametrize("resource", [None, _fake_resource(-1, [], ValueError("não permitido"))])
def test_limit_without_support_returns_false(monkeypatch, resource):
    monkeypatch.setattr(inference.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "resource", resource)
    assert limit_memory(400) is False
