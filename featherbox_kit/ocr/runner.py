"""Lê o texto de imagens num processo separado, sem Qt.

``extract([Path("foto.png")])`` devolve um ``Document`` por arquivo; ``layout.to_text(page.items)``
monta o texto de cada página. Usa multiprocessing com "spawn": o programa que chama precisa da
guarda ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import processes
from . import layout, worker

EXTENSIONS = ("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif")


class OcrError(Exception):
    pass


class Cancelled(OcrError):
    pass


@dataclass
class Page:
    items: list[layout.Item]
    rotation: int = 0
    width: int = 0
    height: int = 0


@dataclass
class Document:
    name: str
    pages: list[Page] = field(default_factory=list)
    error: str = ""


@dataclass
class Status:
    """Atualizado pela thread que acompanha o processo; lido pela interface."""

    stage: str = ""
    fraction: float = 0.0


def validate(sources: Sequence[Path]) -> None:
    if not sources:
        raise OcrError("Escolha ou cole uma imagem.")
    for source in sources:
        if not source.is_file():
            raise OcrError(f"{source.name}: o arquivo não existe.")
        if source.suffix.lower().lstrip(".") not in EXTENSIONS:
            raise OcrError(f"{source.name}: não é uma imagem suportada.")


def extract(
    sources: Sequence[Path],
    *,
    auto_rotate: bool = True,
    status: Status | None = None,
    on_status: Callable[[Status], None] | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] = worker.run,
) -> list[Document]:
    """Reconhece o texto num processo separado. Bloqueia: chame fora da thread da interface.

    Com vários arquivos, o que não pôde ser lido volta com ``error``; com um só, levanta
    ``OcrError``. ``on_status`` é chamado a cada mudança de ``status``, na mesma thread.
    """
    validate(sources)
    status = status or Status()

    def message(kind: str, value: Any) -> None:
        if kind == "stage":
            status.stage = value
        elif kind == "progress":
            status.fraction = value
        if on_status is not None:
            on_status(status)

    task = {"sources": [str(s) for s in sources], "auto_rotate": auto_rotate}
    try:
        raw = processes.run_process(target, task, on_message=message, cancel=cancel, name="OCR")
    except processes.ProcessCancelled:
        raise Cancelled("Leitura cancelada.") from None
    except processes.ProcessError as error:
        raise OcrError(str(error)) from None
    return [
        Document(
            entry["name"],
            [
                Page(
                    [layout.Item(*values) for values in page["items"]],
                    page["rotation"],
                    page["width"],
                    page["height"],
                )
                for page in entry["pages"]
            ],
            entry["error"],
        )
        for entry in raw
    ]
