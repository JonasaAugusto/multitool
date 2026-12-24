"""Toca um WAV curto sem travar quem chama. Só no Windows, com a biblioteca padrão (sem Qt)."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def available() -> bool:
    return importlib.util.find_spec("winsound") is not None


def play(path: Path) -> None:
    """Começa a tocar e volta na hora. O som que estiver tocando é interrompido.

    RuntimeError se o Windows recusar. Sem saída de áudio, o Windows pode só não tocar nada.
    """
    import winsound

    flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
    winsound.PlaySound(str(path), flags)


def stop() -> None:
    import winsound

    winsound.PlaySound(None, 0)
