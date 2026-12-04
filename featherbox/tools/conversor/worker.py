"""Processo separado das conversões de imagem e documento (a memória volta ao sistema)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def run(queue: Any, task: dict[str, Any]) -> None:
    try:
        queue.put(("done", convert(task)))
    except MemoryError:
        queue.put(("error", "Memória insuficiente para este arquivo."))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        from featherbox.tools.conversor.formats import ConversionError

        if isinstance(error, ConversionError):
            queue.put(("error", str(error)))
        else:
            queue.put(
                (
                    "error",
                    f"Não foi possível converter ({type(error).__name__}): {str(error)[:200]}",
                )
            )


def convert(task: dict[str, Any]) -> str:
    """Executa uma conversão. Devolve o caminho gerado (a extensão pode virar zip)."""
    from featherbox.tools.conversor import formats

    sources = [Path(s) for s in task["sources"]]
    destination = Path(task["destination"])
    target, quality = task["target"], task["quality"]
    max_side, compress = task["max_side"], task["mode"] == "compactar"
    source = sources[0]
    ext = formats.extension(source)
    category = formats.category_of(ext)

    if target == "zip":
        from featherbox.tools.conversor import compress as packer

        packer.make_zip([(s, s.name) for s in sources], destination)
    elif category == formats.IMAGE:
        from featherbox.tools.conversor import images

        if target == "pdf":
            images.to_pdf(sources, destination, quality, max_side)
        else:
            images.convert(source, destination, target, quality, max_side, compress)
    elif ext == "pdf" and target == "pdf":
        from featherbox.tools.conversor import compress as packer

        packer.compress_pdf(source, destination, quality, max_side)
    elif ext == "docx" and target == "docx":
        from featherbox.tools.conversor import compress as packer

        packer.compress_docx(source, destination, quality, max_side)
    elif ext == "pdf" and target in ("png", "jpg"):
        from featherbox.tools.conversor import images

        produced = images.pdf_to_images(source, destination, target, quality, max_side)
        if produced != target:
            renamed = destination.with_suffix(f".{produced}")
            destination.replace(renamed)
            destination = renamed
    elif category == formats.DOCUMENT:
        from featherbox.tools.conversor import documents

        documents.write(documents.read(source), destination, target, ext)
    else:
        raise formats.ConversionError(f"Não sei converter .{ext} para .{target}.")
    return str(destination)
