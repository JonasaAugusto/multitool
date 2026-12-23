"""Cria uma cópia do arquivo sem os metadados, sem Qt. O original só é lido."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from featherbox_kit.files import FileError, same_file

from . import images, media, office, pdf
from .report import Cancelled, CleanError, Report

EXTENSIONS = {
    "jpeg": (".jpg", ".jpeg", ".jpe", ".jfif"),
    "png": (".png", ".apng"),
    "webp": (".webp",),
    "pdf": (".pdf",),
    "docx": (".docx",),
    "xlsx": (".xlsx",),
    "pptx": (".pptx",),
}
NAMES = {"jpeg": "JPEG", "png": "PNG", "webp": "WebP", "pdf": "PDF"}
NAMES |= {"docx": "DOCX", "xlsx": "XLSX", "pptx": "PPTX"}
EXTENSIONS |= {kind: (f".{kind}",) for kind in media.FORMATS}
NAMES |= {kind: kind.upper() for kind in media.FORMATS} | {"webm": "WebM", "opus": "Opus"}
MACROS = (".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".xlsb", ".potm", ".ppsm")
OLD = (".doc", ".xls", ".ppt", ".dot", ".pps")


def suggested_name(source: Path) -> str:
    """``foto.jpg`` vira ``foto-sem-metadados.jpg``."""
    source = Path(source)
    return f"{source.stem}-sem-metadados{source.suffix}"


def destinations(
    sources: Sequence[Path], folder: Path, *, skip_existing: bool = False
) -> list[Path]:
    """Um caminho em ``folder`` para cada arquivo. Nomes repetidos ganham número: ``… (2).jpg``.

    ``skip_existing`` também numera quando já existe na pasta um arquivo com aquele nome.
    """
    taken: set[str] = set()
    chosen = []
    for source in sources:
        first = path = Path(folder) / suggested_name(source)
        number = 2
        while path.name.casefold() in taken or (skip_existing and os.path.lexists(path)):
            path = first.with_name(f"{first.stem} ({number}){first.suffix}")
            number += 1
        taken.add(path.name.casefold())
        chosen.append(path)
    return chosen


def explain(error: Exception) -> str:
    """Mensagem para o usuário. De um erro inesperado, só o tipo: o texto pode trazer dados."""
    if isinstance(error, CleanError | FileError):
        return str(error)
    if isinstance(error, FileExistsError):
        return f"{Path(error.filename or 'O destino').name} já existe na pasta de destino."
    if isinstance(error, OSError):
        return f"Não foi possível gravar a cópia: {error.strerror or 'erro do sistema'}."
    return f"Erro inesperado ({type(error).__name__}). Nada foi salvo."


def clean(source: Path, partial: Path, *, accept_loss: bool = False, cancel: Any = None) -> Report:
    """Grava em ``partial`` uma cópia de ``source`` sem os metadados e conta o que saiu e ficou.

    ``partial`` não pode existir: use o caminho dado por ``saving_to``, que só vira o arquivo
    definitivo se nada falhar. Em erro (``CleanError``) ou cancelamento, ele é apagado.
    ``cancel`` é um ``threading.Event``. ``accept_loss`` aceita a perda que ``NeedsConsent`` avisa,
    como a da assinatura digital; imagens nunca a pedem. PDF é limpo em outro processo: o programa
    que chama precisa da guarda ``if __name__ == "__main__":``. Áudio e vídeo usam o ffmpeg.
    """
    source, partial = Path(source), Path(partial)

    def check() -> None:
        if cancel is not None and cancel.is_set():
            raise Cancelled

    try:
        if os.path.lexists(partial):
            reason = "é o próprio original" if same_file(source, partial) else "já existe"
            raise CleanError(f"O destino {reason}. Nada foi alterado.")
        kind = identify(source)
        check()
        try:
            if kind == "pdf":
                return pdf.clean_pdf(source, partial, accept_loss=accept_loss, cancel=cancel)
            if kind in ("docx", "xlsx", "pptx"):
                return office.clean_office(source, partial, accept_loss=accept_loss, check=check)
            if kind in media.FORMATS:
                return media.clean_media(source, partial, kind, cancel)
            return images.clean_image(source, partial, check)
        except BaseException:
            with contextlib.suppress(OSError):
                partial.unlink(missing_ok=True)
            raise
    except OSError as error:
        raise CleanError(
            f"Não foi possível ler {source.name} ou gravar a cópia: {error.strerror or 'erro'}."
        ) from error
    except MemoryError as error:
        raise CleanError(
            "Falta memória livre para um arquivo deste tamanho. Nada foi salvo."
        ) from error


def identify(source: Path) -> str:
    """Tipo pelo conteúdo; levanta ``CleanError`` se não houver suporte ou a extensão mentir."""
    source = Path(source)
    if not source.is_file():
        raise CleanError(f"{source.name} não existe ou não é um arquivo comum.")
    if source.stat().st_size == 0:
        raise CleanError(f"{source.name} está vazio.")
    suffix = source.suffix.lower()
    with source.open("rb") as stream:
        head = stream.read(1024)
    kind = "pdf" if b"%PDF-" in head else images.detect(head[:12]) or media.detect(head, suffix)
    limit, amount = (
        (media.MAX_BYTES, "20 GB") if kind in media.FORMATS else (images.MAX_BYTES, "500 MB")
    )
    if source.stat().st_size > limit:
        raise CleanError(f"{source.name} passa do limite de {amount}.")
    if suffix in MACROS:
        raise CleanError(
            "Arquivos do Office com macros não são aceitos. Salve uma cópia sem macros, como "
            ".docx, .xlsx ou .pptx, e limpe a cópia."
        )
    if suffix in OLD:
        raise CleanError(
            "Formatos antigos do Office não são aceitos. Salve uma cópia como .docx, .xlsx ou "
            ".pptx e limpe a cópia."
        )
    if head.startswith(b"\xd0\xcf\x11\xe0") and suffix in (".docx", ".xlsx", ".pptx"):
        raise CleanError(
            f"{source.name} tem senha ou está num formato antigo. Salve uma cópia sem senha e "
            "limpe a cópia."
        )
    if head.startswith(b"PK"):
        kind = office.detect(source)
    expected = next((name for name, suffixes in EXTENSIONS.items() if suffix in suffixes), None)
    if kind is None and expected is None:
        raise CleanError(f"Tipo de arquivo não aceito. Aceitos: {', '.join(NAMES.values())}.")
    if kind is None:
        raise CleanError(
            f"{source.name} não contém um arquivo {NAMES[expected]}: está corrompido ou a extensão "
            "foi trocada."
        )
    if kind != expected:
        raise CleanError(
            f"O conteúdo de {source.name} é {NAMES[kind]}, mas a extensão é "
            f"{suffix or 'vazia'}. Renomeie para {EXTENSIONS[kind][0]} e tente de novo."
        )
    return kind
