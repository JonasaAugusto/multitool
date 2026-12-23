"""Formatos de saída do OCR, sem Qt. A leitura das imagens vem de ``featherbox_kit.ocr``.

Uso: ``to_text(extract([Path("foto.png")]))``, sob ``if __name__ == "__main__":``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from featherbox_kit.ocr import layout
from featherbox_kit.ocr.runner import (
    EXTENSIONS,
    Cancelled,
    Document,
    OcrError,
    Page,
    Status,
    extract,
    validate,
)

__all__ = [
    "EXTENSIONS",
    "FORMATS",
    "LAYOUTS",
    "LOW_CONFIDENCE",
    "Cancelled",
    "Document",
    "OcrError",
    "Page",
    "Status",
    "extract",
    "statistics",
    "to_json",
    "to_text",
    "validate",
]

FORMATS = ("txt", "json")
LAYOUTS = layout.LAYOUTS
LOW_CONFIDENCE = 0.80


def _document_text(document: Document, mode: str) -> str:
    if document.error:
        return f"[{document.error}]"
    pages = [layout.to_text(page.items, mode) for page in document.pages]
    return "\n\n".join(p for p in pages if p)


def to_text(documents: Sequence[Document], mode: str = "linhas") -> str:
    if mode not in LAYOUTS:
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
