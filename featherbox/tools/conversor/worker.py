"""Processo separado das conversões de imagem e documento (a memória volta ao sistema)."""

from __future__ import annotations

import signal
from pathlib import Path
from typing import Any


def run(queue: Any, task: dict[str, Any]) -> None:
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    queue.put(_attempt(task))


def serve(connection: Any) -> None:
    """Converte uma imagem por pedido, até o canal fechar (``pool.convert_all`` é quem pede).

    Antes de decodificar, diz quanta memória a imagem deve pedir (só o cabeçalho é lido) e espera
    a vez: o teto de memória do lote é de quem abriu este processo.
    """
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        while (task := connection.recv()) is not None:
            connection.send(("size", _memory(task)))
            if connection.recv() != "go":
                return
            connection.send(_attempt(task))
    except (EOFError, OSError):  # o canal fechou: o lote acabou ou foi cancelado
        return
    finally:
        connection.close()


def _memory(task: dict[str, Any]) -> int:
    try:
        from . import images

        return images.memory_estimate(Path(task["sources"][0]), task["target"], task["max_side"])
    except Exception:  # ilegível: quem explica o motivo é a conversão
        return 0


def _attempt(task: dict[str, Any]) -> tuple[str, str]:
    """("done", caminho) ou ("error", texto): o processo precisa sempre explicar por que parou."""
    try:
        return "done", convert(task)
    except MemoryError:
        return "error", "Memória insuficiente para este arquivo."
    except Exception as error:
        from .formats import ConversionError

        if isinstance(error, ConversionError):
            return "error", str(error)
        return (
            "error",
            f"Não foi possível converter ({type(error).__name__}): {str(error)[:200]}",
        )


def convert(task: dict[str, Any]) -> str:
    """Executa uma conversão. Devolve o caminho gerado (a extensão pode virar zip)."""
    from . import formats

    sources = [Path(s) for s in task["sources"]]
    destination = Path(task["destination"])
    target, quality = task["target"], task["quality"]
    max_side, compress = task["max_side"], task["mode"] == "compactar"
    source = sources[0]
    ext = formats.extension(source)
    category = formats.category_of(ext)

    if target == "zip":
        from . import compress as packer

        packer.make_zip([(s, s.name) for s in sources], destination)
    elif category == formats.IMAGE:
        from . import images

        if target == "pdf":
            images.to_pdf(sources, destination, quality, max_side)
        else:
            images.convert(source, destination, target, quality, max_side, compress)
    elif ext == "pdf" and target == "pdf":
        from . import compress as packer

        packer.compress_pdf(source, destination, quality, max_side)
    elif ext == "docx" and target == "docx":
        from . import compress as packer

        packer.compress_docx(source, destination, quality, max_side)
    elif ext == "pdf" and target in ("png", "jpg"):
        from . import images

        produced = images.pdf_to_images(source, destination, target, quality, max_side)
        if produced != target:
            renamed = destination.with_suffix(f".{produced}")
            destination.replace(renamed)
            destination = renamed
    elif category == formats.DOCUMENT:
        from . import documents

        documents.write(documents.read(source), destination, target, ext)
    else:
        raise formats.ConversionError(f"Não sei converter .{ext} para .{target}.")
    return str(destination)
