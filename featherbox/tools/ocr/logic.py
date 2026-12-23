"""Execução do OCR e formatos de saída, sem Qt.

Reuso fora do app: `extract([Path("foto.png")])` devolve os documentos; `to_text(documentos)`.
"""

from __future__ import annotations

import json
import multiprocessing
import queue as queue_module
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from featherbox.tools.ocr import worker
from featherbox_kit.ocr import layout

EXTENSIONS = ("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif")
FORMATS = ("txt", "json")
LOW_CONFIDENCE = 0.80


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
    cancel: threading.Event | None = None,
    target: Callable[..., None] = worker.run,
) -> list[Document]:
    """Reconhece o texto num processo separado. Bloqueia: chame fora da thread da interface."""
    validate(sources)
    status = status or Status()

    def message(kind: str, value: Any) -> None:
        if kind == "stage":
            status.stage = value
        elif kind == "progress":
            status.fraction = value

    task = {"sources": [str(s) for s in sources], "auto_rotate": auto_rotate}
    raw = run_process(target, task, message, cancel or threading.Event())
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


def run_process(
    target: Callable[..., None],
    task: dict[str, Any],
    on_message: Callable[[str, Any], None],
    cancel: threading.Event,
) -> Any:
    """Executa target(fila, task) num processo novo e devolve o valor da mensagem "done"."""
    if cancel.is_set():
        raise Cancelled("Leitura cancelada.")
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    process = context.Process(target=target, args=(messages, task), daemon=True)
    process.start()
    try:
        ended = False
        while True:
            if cancel.is_set():
                raise Cancelled("Leitura cancelada.")
            try:
                kind, value = messages.get(timeout=0.1)
            except queue_module.Empty:
                if ended:
                    raise OcrError(
                        f"O processo de OCR encerrou sem resposta (código {process.exitcode})."
                    ) from None
                ended = not process.is_alive()
                continue
            if kind == "done":
                return value
            if kind == "error":
                raise OcrError(value)
            on_message(kind, value)
    finally:
        process.join(timeout=0 if cancel.is_set() else 15)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
        if process.is_alive():
            process.kill()
            process.join()
        messages.close()
        messages.cancel_join_thread()


# -- saídas --------------------------------------------------------------------
def _document_text(document: Document, mode: str) -> str:
    if document.error:
        return f"[{document.error}]"
    pages = [layout.to_text(page.items, mode) for page in document.pages]
    return "\n\n".join(p for p in pages if p)


def to_text(documents: Sequence[Document], mode: str = "linhas") -> str:
    if mode not in layout.LAYOUTS:
        raise OcrError(f"Disposição desconhecida: {mode}")
    if len(documents) == 1:
        text = _document_text(documents[0], mode)
    else:
        text = "\n\n".join(f"=== {d.name} ===\n{_document_text(d, mode)}" for d in documents)
    return text + "\n" if text else ""


def to_json(documents: Sequence[Document]) -> str:
    data = [
        {
            "arquivo": d.name,
            "erro": d.error,
            "paginas": [
                {
                    "rotacao": p.rotation,
                    "largura": p.width,
                    "altura": p.height,
                    "texto": layout.to_text(p.items),
                    "trechos": [
                        {
                            "texto": i.text,
                            "confianca": round(i.score, 4),
                            "caixa": [round(v) for v in (i.left, i.top, i.right, i.bottom)],
                        }
                        for i in p.items
                    ],
                }
                for p in d.pages
            ],
        }
        for d in documents
    ]
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def statistics(documents: Sequence[Document]) -> tuple[int, int]:
    """(trechos reconhecidos, trechos de baixa confiança)."""
    items = [i for d in documents for p in d.pages for i in p.items]
    return len(items), sum(i.score < LOW_CONFIDENCE for i in items)
