"""Modelos ONNX no kit, com um modelo pequeno que já vem no pacote rapidocr: nada é baixado."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from featherbox_kit import inference
from featherbox_kit.inference import (
    InferenceError,
    available_memory,
    default_threads,
    open_session,
)
from featherbox_kit.ocr.engine import models_folder

MODEL = models_folder() / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"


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
