"""Peça comum dos modelos ONNX: sessão com pouca memória, para usar num processo separado.

O alvo é só a CPU: nenhuma placa de vídeo é usada. O onnxruntime é importado dentro das funções,
para que consultar este módulo não custe memória a quem não vai rodar um modelo.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from onnxruntime import InferenceSession

_MAX_THREADS = 8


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

    import onnxruntime

    onnxruntime.disable_telemetry_events()
    options = onnxruntime.SessionOptions()
    options.enable_cpu_mem_arena = False
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.log_severity_level = 3  # só erros
    try:
        return onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
    except Exception:  # os erros do onnxruntime só têm Exception em comum e citam o caminho inteiro
        raise InferenceError(
            f"O modelo {path.name} está corrompido ou não é compatível. Baixe-o de novo."
        ) from None
