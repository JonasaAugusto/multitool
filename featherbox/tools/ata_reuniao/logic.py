"""Regras comuns à tela e à linha de comando (sem Qt).

As etapas ficam em módulos próprios: ``audio`` transcreve, ``transcript`` lê e edita, ``minutes``
pede a ata, ``verify`` confere cada item, ``edits`` guarda as correções e ``export`` escreve.
"""

from __future__ import annotations

import os
from collections.abc import Collection
from pathlib import Path

from .saved import with_warnings
from .transcript import Transcript, from_editable, with_speakers


def default_models_dir() -> Path:
    """Pasta própria, fora do app; quem procura o modelo olha antes a comum. Não cria nada."""
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "ata_reuniao" / "modelos"


def reviewed(text: str, original: Transcript, confirmed: Collection[str] = ()) -> Transcript:
    """O texto revisado, com os horários e os avisos de ``original``.

    Sem os avisos, a ata de uma gravação cortada pareceria inteira. ``confirmed`` são os nomes que
    o usuário disse serem de quem falou; se os do texto já são outros, ninguém é dado como autor.
    """
    found = with_warnings(from_editable(text, original), original.warnings)
    if found.speakers_confirmed:  # marcados no arquivo, ou entre colchetes por quem revisou
        return found
    return with_speakers(found, bool(confirmed) and set(confirmed) == set(found.speakers))
