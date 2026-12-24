"""Se uma pasta é sincronizada com a nuvem: lá, trocar um nome chega aos outros aparelhos."""

from __future__ import annotations

import os
from pathlib import Path

# Fora do disco, baixado ao abrir, "sempre neste dispositivo" e "liberar espaço", nessa ordem.
_CLOUD = 0x1000 | 0x40000 | 0x400000 | 0x80000 | 0x100000
_TAG, _TAG_MASK = 0x9000001A, 0xFFFF0FFF  # marca das pastas de provedores de nuvem do Windows
_VARIABLES = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")


def synced(folder: Path) -> bool:
    """Pelas marcas da pasta e das de cima, sem abrir nem baixar nada.

    Reconhece o OneDrive e quem usa o mesmo recurso do Windows. Um programa que só copia a pasta em
    segundo plano não deixa marca, e o resultado é False.
    """
    roots = [Path(value) for name in _VARIABLES if (value := os.environ.get(name))]
    if any(folder.is_relative_to(root) for root in roots):
        return True
    return any(_marked(path) for path in (folder, *folder.parents))


def _marked(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    return bool(getattr(info, "st_file_attributes", 0) & _CLOUD) or tag & _TAG_MASK == _TAG
