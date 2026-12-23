"""Análise do espaço ocupado por uma pasta, só para leitura.

Nada aqui apaga, move, altera ou abre arquivos: só lista pastas e lê os atributos.
"""

from __future__ import annotations

import unicodedata

_UNITS = ("KB", "MB", "GB", "TB", "PB")
_JOINERS = "\u200c\u200d"  # usados em emojis e em alguns idiomas; não mudam a ordem do texto


class DiskError(ValueError):
    """Erro com mensagem pronta para o usuário."""


def format_size(value: int) -> str:
    """Tamanho em múltiplos de 1024, como no Explorer: ``1,5 GB``."""
    if value < 1024:
        return "1 byte" if value == 1 else f"{value} bytes"
    size = float(value)
    for unit in _UNITS:
        size /= 1024
        if round(size, 1) < 1024 or unit == _UNITS[-1]:
            break
    return f"{size:.1f} {unit}".replace(".", ",")


def visible(text: str) -> str:
    """Troca caracteres de controle e de inversão de texto por marcas como ``<U+202E>``.

    Sem isso, um nome poderia parecer ter outra extensão ou mexer no terminal.
    """
    if text.isascii() and text.isprintable():
        return text
    return "".join(
        f"<U+{ord(char):04X}>"
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") and char not in _JOINERS
        else char
        for char in text
    )
