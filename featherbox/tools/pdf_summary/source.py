"""Lê o que será resumido, antes e à parte de qualquer envio à IA, sem Qt.

``read_path`` e ``read`` são locais. Só ``fetch.fetch`` acessa a rede, para baixar o link pedido.
"""

from __future__ import annotations

import codecs
import threading
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit.net import Download

from . import logic, pages
from .logic import SummaryError

_KINDS = {".pdf": "application/pdf", ".html": "text/html", ".htm": "text/html"}


@dataclass(frozen=True)
class Source:
    document: pages.Document
    pdf: bytes | None = None  # para o OCR e para mostrar a página citada; None em HTML e texto


def read(
    data: bytes,
    name: str,
    kind: str = "",
    charset: str = "",
    *,
    cancel: threading.Event | None = None,
    on_progress: pages.Progress | None = None,
) -> Source:
    """Bloqueia: chame fora da thread da interface."""
    if data[:1024].lstrip().startswith(b"%PDF-") or kind == "application/pdf":
        return Source(pages.read_pdf(data, name, cancel=cancel, on_progress=on_progress), data)
    return Source(pages.from_text(logic.extract_content(name, data, kind, charset)))


def read_path(
    path: Path,
    *,
    cancel: threading.Event | None = None,
    on_progress: pages.Progress | None = None,
) -> Source:
    path = Path(path)
    kind = _KINDS.get(path.suffix.lower(), "")
    try:
        if path.stat().st_size > logic.MAX_FILE_BYTES:
            what = "PDF" if kind == "application/pdf" else "Arquivo"
            limit = logic.MAX_FILE_BYTES // 1048576
            raise SummaryError(f"{what} grande demais (limite de {limit} MB).")
        data = path.read_bytes()
    except OSError as error:
        raise SummaryError("Não foi possível abrir o arquivo.") from error
    data = data.removeprefix(codecs.BOM_UTF8)
    return read(data, path.name, kind, cancel=cancel, on_progress=on_progress)


def read_download(
    download: Download,
    *,
    cancel: threading.Event | None = None,
    on_progress: pages.Progress | None = None,
) -> Source:
    name = logic.public_name(download.url)
    return read(
        download.data,
        name,
        download.content_type,
        download.charset,
        cancel=cancel,
        on_progress=on_progress,
    )
