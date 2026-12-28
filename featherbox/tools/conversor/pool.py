"""Várias imagens convertidas ao mesmo tempo, cada uma num processo separado, sem Qt.

O arquivo da pessoa só é aberto nos processos de conversão, nunca aqui. Cada processo lê o cabeçalho
da imagem, diz quanta memória ela deve pedir e só a decodifica quando recebe a vez: o teto de
memória vale para a soma do que está em andamento.
"""

from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from featherbox_kit.inference import available_memory
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_pool

from . import worker
from .formats import ConversionError
from .media import Cancelled

MAX_WORKERS = 8
# O que uma animação do tamanho máximo (``images.MAX_ANIMATION_PIXELS``) já pedia sozinha. A soma
# do que anda junto não passa disso; uma imagem que peça mais ainda passa, sozinha.
MEMORY_CEILING = 4 * 2**30
_UNKNOWN_FREE = 2 * 2**30  # o sistema não informou a memória livre


def default_workers() -> int:
    """Imagens convertidas ao mesmo tempo: até 8, com um núcleo livre para o resto do computador."""
    return min(MAX_WORKERS, max(1, (os.cpu_count() or 1) - 1))


def memory_budget(free: Callable[[], int | None] = available_memory) -> int:
    """Soma que pode andar junta agora: metade da memória livre de verdade, até o teto."""
    available = free()
    return min(MEMORY_CEILING, (_UNKNOWN_FREE if available is None else available) // 2)


def convert_all(
    tasks: Sequence[dict[str, Any]],
    *,
    cancel: threading.Event,
    done: Callable[[int], None] | None = None,
    workers: int | None = None,
    budget: Callable[[], int] = memory_budget,
) -> list[str | ConversionError | None]:
    """Executa as tarefas de ``worker.convert`` em paralelo e devolve os resultados na ordem delas.

    Cada resultado é o caminho gerado ou o erro da tarefa; ``None`` é a tarefa que nem terminou
    porque outra, antes dela, falhou. O primeiro erro, na ordem, é sempre o mesmo de uma conversão
    por vez. ``done`` recebe quantas já ficaram prontas. Ao cancelar (``Cancelled``) nenhum
    processo sobra, e o destino de uma tarefa interrompida ou com erro é apagado.
    """
    try:
        results = run_pool(
            worker.serve,
            tasks,
            workers=workers or default_workers(),
            budget=budget,
            cancel=cancel,
            done=done,
            discard=_discard,  # pela metade, pareceria pronto
            name="conversão",
        )
    except ProcessCancelled:
        raise Cancelled("Conversão cancelada.") from None
    return [ConversionError(str(r)) if isinstance(r, ProcessError) else r for r in results]


def _discard(task: dict[str, Any]) -> None:
    with contextlib.suppress(OSError):
        Path(task["destination"]).unlink(missing_ok=True)
