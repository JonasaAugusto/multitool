"""Processo separado da transcrição: ao terminar, toda a memória (RAM e VRAM) volta ao sistema.

Só envia mensagens (tipo, valor) pela fila. Não acessa o banco nem grava arquivos.
"""

from __future__ import annotations

import signal
from pathlib import Path
from typing import Any


def run(queue: Any, options: dict[str, Any]) -> None:
    # Num terminal, o Ctrl+C chega também aqui; quem encerra este processo é o principal.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        queue.put(("done", _transcribe(queue, options)))
    except MemoryError:
        queue.put(("error", "Memória insuficiente para o modelo large-v3."))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", str(error) or type(error).__name__))


def _transcribe(queue: Any, options: dict[str, Any]) -> dict[str, Any]:
    from . import audio, system

    queue.put(("stage", "Lendo o áudio…"))
    samples = audio.decode(options["ffmpeg"], Path(options["source"]))

    system.register_cuda_libraries(Path(d) for d in options.get("cuda_dirs", ()))
    from . import engine

    attempts = [(options["device"], options["compute_type"])]
    if options.get("cpu_fallback") and options["device"] == "cuda":
        attempts.append(("cpu", "int8"))
    for position, (device, compute_type) in enumerate(attempts):
        try:
            return _run_on(queue, engine, samples, options, device, compute_type)
        except (RuntimeError, ValueError) as error:
            if position + 1 == len(attempts):
                raise RuntimeError(_explain(error, device)) from error
            queue.put(("restart", "A GPU falhou; continuando na CPU (bem mais lento)…"))
    raise AssertionError("inalcançável")


def _run_on(queue, engine, samples, options, device: str, compute_type: str) -> dict[str, Any]:
    queue.put(("stage", f"Carregando o modelo ({'GPU' if device == 'cuda' else 'CPU'})…"))
    transcriber = engine.load_transcriber(Path(options["model"]), device, compute_type)
    queue.put(("stage", "Transcrevendo…"))
    segments, language = transcriber.transcribe(
        samples,
        language=options.get("language") or None,
        task=options.get("task", "transcribe"),
        on_segment=lambda s: queue.put(("segment", (s.start, s.end, s.text))),
        on_progress=lambda f: queue.put(("progress", f)),
    )
    return {
        "segments": [(s.start, s.end, s.text) for s in segments],
        "language": language,
        "duration": len(samples) / engine.SAMPLE_RATE,
        "device": device,
    }


def _explain(error: Exception, device: str) -> str:
    text = str(error)
    if "memory" in text.lower():
        where = "na GPU" if device == "cuda" else "no computador"
        return f"Memória insuficiente {where}. Feche outros programas e tente de novo."
    return f"O modelo não pôde ser executado: {text[:300]}"
