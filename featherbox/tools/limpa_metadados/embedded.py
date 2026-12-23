"""Imagens dentro de PDF e de documento do Office: passam pelo mesmo limpador das fotos."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import images
from .report import Cancelled, CleanError


@dataclass(frozen=True)
class Embedded:
    data: bytes  # igual à recebida se a imagem foi recusada
    removed: tuple[str, ...] = ()
    remaining: tuple[str, ...] = ()
    refused: bool = False


def clean_embedded(data: bytes, check: Callable[[], None] = lambda: None) -> Embedded:
    """Limpa a imagem. Se o limpador a recusar, ela fica como está e isso é dito."""
    try:
        cleaned, report = images.clean_data(data, check)
    except Cancelled:
        raise
    except CleanError:
        return Embedded(data, refused=True)
    return Embedded(
        cleaned,
        tuple(dict.fromkeys(finding.name for finding in report.removed)),
        tuple(dict.fromkeys(finding.name for finding in report.remaining)),
    )
