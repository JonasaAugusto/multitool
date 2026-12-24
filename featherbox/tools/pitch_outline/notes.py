"""Leitura de notas, no próprio computador e sem Qt."""

from __future__ import annotations

from pathlib import PurePath

from .logic import InputError

MAX_BYTES = 200 * 1024
EXTENSIONS = (".md", ".markdown", ".txt")


def read(name: str, data: bytes) -> str:
    """Texto de um .md ou .txt em UTF-8 ou cp1252, com quebras de linha simples."""
    suffix = PurePath(name).suffix.lower()
    if suffix and suffix not in EXTENSIONS:
        raise InputError("Use um arquivo de texto .md ou .txt.")
    if len(data) > MAX_BYTES:
        raise InputError(f"Arquivo grande demais (máximo de {MAX_BYTES // 1024} KB).")
    if b"\0" in data:
        raise InputError("O arquivo não é um texto em UTF-8 ou Windows-1252.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise InputError("O arquivo não é um texto em UTF-8 ou Windows-1252.") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")
