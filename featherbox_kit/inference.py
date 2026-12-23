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
    except Exception as error:  # os do onnxruntime só têm Exception em comum e citam o caminho
        if is_out_of_memory(error):
            message = f"Faltou memória para abrir o modelo {path.name}."
            raise InferenceError(message) from MemoryError()
        if isinstance(error, ImportError):
            raise  # falta o pacote: não é problema do modelo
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


class _JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", ctypes.c_uint32),
        ("working_set", ctypes.c_size_t * 2),
        ("active", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32 * 2),
        ("counters", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peaks", ctypes.c_size_t * 2),
    ]


def limit_memory(limit: int) -> bool:
    """Põe um teto, em bytes, na memória deste processo; False se o sistema não permitir.

    Chame só dentro do processo filho (o ``target`` de ``run_process``), nunca no app: o teto não
    pode ser retirado. Chame antes de importar numpy e onnxruntime. Acima do teto, a reserva falha:
    em geral vira uma exceção que ``is_out_of_memory`` reconhece, mas uma biblioteca nativa pode
    encerrar o processo, e aí quem chamou ``run_process`` recebe ``ProcessError``.

    O que conta é a memória reservada, maior que a usada. Só importar o numpy já reserva memória
    para cada núcleo do processador: com 12 núcleos, 350 MB não bastaram.
    """
    if sys.platform == "win32":
        return _limit_with_job(limit)
    try:
        import resource

        hard = resource.getrlimit(resource.RLIMIT_AS)[1]
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)  # um teto que já existe só pode baixar
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, AttributeError, ValueError, OSError):
        return False
    return True


def _limit_with_job(limit: int) -> bool:
    kernel = ctypes.WinDLL("kernel32")
    handle, pointer = ctypes.c_void_p, ctypes.c_void_p
    signatures = {
        "CreateJobObjectW": (handle, pointer, ctypes.c_wchar_p),
        "SetInformationJobObject": (ctypes.c_int, handle, ctypes.c_int, pointer, ctypes.c_uint32),
        "GetCurrentProcess": (handle,),
        "AssignProcessToJobObject": (ctypes.c_int, handle, handle),
        "CloseHandle": (ctypes.c_int, handle),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, arguments
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return False
    limits = _JobLimits(flags=0x100, process_memory=limit)  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    size = ctypes.sizeof(limits)
    if kernel.SetInformationJobObject(
        job, 9, ctypes.byref(limits), size
    ) and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        return True  # o identificador fica aberto de propósito: vale enquanto o processo viver
    kernel.CloseHandle(job)
    return False


def is_out_of_memory(error: BaseException) -> bool:
    """Diz se o erro, do Python, do numpy ou do onnxruntime, foi falta de memória."""
    if isinstance(error, MemoryError) or isinstance(error.__cause__, MemoryError):
        return True
    if isinstance(error, ImportError) and sys.platform == "win32":
        # A biblioteca não coube no teto. O Python repassa só o texto do Windows, já traduzido.
        return ctypes.FormatError(1455).strip() in str(error)  # ERROR_COMMITMENT_LIMIT
    if not type(error).__module__.startswith("onnxruntime."):
        return False
    text = str(error).lower()
    return any(mark in text for mark in _OUT_OF_MEMORY)
