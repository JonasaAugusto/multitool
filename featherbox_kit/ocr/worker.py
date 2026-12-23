"""Processo separado do OCR: modelos e imagens saem da memória quando ele termina."""

from __future__ import annotations

import signal
from pathlib import Path
from typing import Any


def run(queue: Any, task: dict[str, Any]) -> None:
    # Num terminal, o Ctrl+C chega também aqui; quem encerra este processo é o principal.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        queue.put(("done", _recognize(queue, task)))
    except MemoryError:
        queue.put(("error", "Memória insuficiente para esta imagem."))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", str(error) or type(error).__name__))


def _recognize(queue: Any, task: dict[str, Any]) -> list[dict[str, Any]]:
    from . import engine

    sources = [Path(s) for s in task["sources"]]
    queue.put(("stage", "Carregando os modelos…"))
    read = engine.load_engine()
    results = []
    for index, source in enumerate(sources):
        queue.put(("stage", f"Lendo {source.name} ({index + 1} de {len(sources)})…"))
        entry: dict[str, Any] = {"name": source.name, "pages": [], "error": ""}
        try:
            for number, (total, image) in enumerate(engine.load_pages(source)):
                entry["pages"].append(engine.recognize(read, image, task["auto_rotate"]).as_dict())
                queue.put(("progress", (index + (number + 1) / total) / len(sources)))
        except engine.OcrError as error:
            if len(sources) == 1:
                raise
            entry["pages"] = []
            entry["error"] = str(error)  # um arquivo ruim não derruba o lote
        results.append(entry)
        queue.put(("progress", (index + 1) / len(sources)))
    return results
