"""Cria uma cópia do arquivo sem os metadados, sem Qt. O original só é lido."""

from __future__ import annotations

from pathlib import Path


def suggested_name(source: Path) -> str:
    """``foto.jpg`` vira ``foto-sem-metadados.jpg``."""
    source = Path(source)
    return f"{source.stem}-sem-metadados{source.suffix}"
