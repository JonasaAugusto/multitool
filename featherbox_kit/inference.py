"""Peça comum dos modelos ONNX: sessão com pouca memória, para usar num processo separado.

O alvo é só a CPU: nenhuma placa de vídeo é usada. O onnxruntime é importado dentro das funções,
para que consultar este módulo não custe memória a quem não vai rodar um modelo.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from onnxruntime import InferenceSession

_MAX_THREADS = 8
# O onnxruntime não tem um erro próprio para falta de memória: só o texto diz.
_OUT_OF_MEMORY = ("bad allocation", "bad_alloc", "failed to allocate memory")


class InferenceError(Exception):
    """O modelo não pôde ser usado. A mensagem pode ser mostrada ao usuário."""


def default_threads() -> int:
    """Até 8 threads, com um núcleo livre para o resto do computador quando há mais de um."""
    return min(_MAX_THREADS, max(1, (os.cpu_count() or 1) - 1))


def open_session(path: Path, *, threads: int) -> InferenceSession:
    """Abre o modelo na CPU, sem telemetria e sem a reserva antecipada de memória (arena)."""
    try:
        usable = path.is_file() and path.stat().st_size > 0
    except OSError:
        usable = False
    if not usable:
        raise InferenceError(f"O modelo {path.name} não foi encontrado ou está vazio.")

    try:
        import onnxruntime

        onnxruntime.disable_telemetry_events()
        options = onnxruntime.SessionOptions()
        options.enable_cpu_mem_arena = False
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3  # só erros
        return onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
    except ImportError:
        raise
    except Exception as error:  # os do onnxruntime só têm Exception em comum e citam o caminho
        if is_out_of_memory(error):
            message = f"Faltou memória para abrir o modelo {path.name}."
            raise InferenceError(message) from MemoryError()
        message = f"O modelo {path.name} está corrompido ou não é compatível. Baixe-o de novo."
        raise InferenceError(message) from None


# -- memória -----------------------------------------------------------------
class _MemoryStatus(ctypes.Structure):  # MEMORYSTATUSEX
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("load", ctypes.c_uint32),
        ("total", ctypes.c_uint64),
        ("available", ctypes.c_uint64),
        ("page_file_total", ctypes.c_uint64),
        ("page_file_available", ctypes.c_uint64),
        ("virtual_total", ctypes.c_uint64),
        ("virtual_available", ctypes.c_uint64),
        ("extended_virtual_available", ctypes.c_uint64),
    ]


def available_memory() -> int | None:
    """Bytes de memória física livres agora, ou None se o sistema não informar."""
    if sys.platform == "win32":
        query = ctypes.WinDLL("kernel32").GlobalMemoryStatusEx
        query.argtypes, query.restype = [ctypes.c_void_p], ctypes.c_int
        status = _MemoryStatus(size=ctypes.sizeof(_MemoryStatus))
        return status.available if query(ctypes.byref(status)) else None
    try:
        free = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):  # o macOS não informa as páginas livres
        return None
    return free if free > 0 else None


def is_out_of_memory(error: BaseException) -> bool:
    """Diz se o erro, do Python, do numpy ou do onnxruntime, foi falta de memória."""
    if isinstance(error, MemoryError) or isinstance(error.__cause__, MemoryError):
        return True
    if not type(error).__module__.startswith("onnxruntime."):
        return False
    text = str(error).lower()
    return any(mark in text for mark in _OUT_OF_MEMORY)
