"""Diário dos lotes: o que cada arquivo era e vai virar, gravado antes da primeira mudança.

O diário não diz em que passo o trabalho parou. Depois de uma queda, ``apply.inspect`` descobre
pelo identificador onde cada arquivo está, e por isso nada precisa ser gravado entre os passos.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from featherbox_kit.data import DataStore

from . import names

KEPT = 20
RUNNING, DONE, UNDONE, LOST = "em andamento", "concluído", "desfeito", "não encontrado"
_BATCHES = "lotes"
_ID = re.compile(r"[0-9a-f]{12}")
_LONGEST_EXTENSION = 20


class RenameError(Exception):
    """O lote não pôde começar, e nada mudou. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class Entry:
    """Um arquivo do lote. ``file_id`` é 0 em disco que não dá identificador estável."""

    folder: Path
    old: str
    temporary: str
    new: str
    volume: int
    file_id: int
    size: int
    modified: int


@dataclass(frozen=True)
class Batch:
    id: str
    created: datetime
    state: str
    entries: tuple[Entry, ...]


def new_batch(entries: Iterable[Entry]) -> Batch:
    """Um lote ainda não gravado; os nomes provisórios são definidos aqui."""
    batch_id = secrets.token_hex(6)
    named = tuple(
        replace(entry, temporary=_temporary(batch_id, number, entry.old))
        for number, entry in enumerate(entries, 1)
    )
    return Batch(batch_id, datetime.now(UTC), RUNNING, named)


class Journal:
    """Os últimos lotes, num ``DataStore``: o banco cifrado do app ou um ``JsonData``, sem cifra."""

    def __init__(self, data: DataStore) -> None:
        self._data = data

    def batches(self) -> list[Batch]:
        """Do mais antigo para o mais novo, sem os registros que não dá para entender."""
        return [batch for _, batch in self._read() if batch]

    def pending(self) -> Batch | None:
        """O lote que não chegou ao fim, à espera de ser desfeito ou concluído."""
        return self._newest(RUNNING)

    def last(self) -> Batch | None:
        """O último lote que ainda pode ser desfeito."""
        return self._newest(DONE, LOST)

    def warning(self) -> str:
        """Aviso sobre registros estragados, que são ignorados, ou ``""``."""
        broken = sum(batch is None for _, batch in self._read())
        if not broken:
            return ""
        what = "1 registro estragado" if broken == 1 else f"{broken} registros estragados"
        return f"O histórico tem {what}; nenhum arquivo é alterado por causa disso."

    def begin(self, batch: Batch) -> None:
        """Grava o lote antes de qualquer mudança. Recusa se houver outro pendente."""
        value = _to_json(batch)
        with self._data.transaction():
            if self.pending():
                raise RenameError(
                    "Um lote anterior não terminou. Desfaça ou conclua esse lote antes de "
                    "renomear outros arquivos."
                )
            self._data.put(_BATCHES, batch.id, value)
            finished = [
                old.id for old in self.batches() if old.state != RUNNING and old.id != batch.id
            ]
            for old_id in finished[: max(0, len(finished) + 1 - KEPT)]:
                self._data.remove(_BATCHES, old_id)

    def mark(self, batch: Batch, state: str) -> Batch:
        """Grava o estado do lote, que volta ao diário se tiver sido apagado."""
        marked = replace(batch, state=state)
        self._data.put(_BATCHES, batch.id, _to_json(marked))
        return marked

    def forget(self, batch: Batch) -> None:
        self._data.remove(_BATCHES, batch.id)

    def clear(self) -> None:
        """Apaga os nomes guardados, menos os do lote pendente, que ainda são necessários."""
        with self._data.transaction():
            for batch_id, batch in self._read():
                if batch is None or batch.state != RUNNING:
                    self._data.remove(_BATCHES, batch_id)

    def _newest(self, *states: str) -> Batch | None:
        return next((batch for batch in reversed(self.batches()) if batch.state in states), None)

    def _read(self) -> list[tuple[str, Batch | None]]:
        return [(key, _from_json(key, value)) for key, value in self._data.items(_BATCHES)]


def _temporary(batch_id: str, number: int, old: str) -> str:
    extension = names.split_name(old)[1]
    if len(extension) > _LONGEST_EXTENSION:  # o provisório também tem limite de tamanho
        extension = ""
    return f"~renomeando-{batch_id}-{number}{extension}"


def _to_json(batch: Batch) -> dict[str, Any]:
    return {
        "criado": batch.created.isoformat(),
        "estado": batch.state,
        "arquivos": [
            {
                "pasta": str(entry.folder),
                "atual": entry.old,
                "provisorio": entry.temporary,
                "novo": entry.new,
                "volume": entry.volume,
                "identificador": entry.file_id,
                "tamanho": entry.size,
                "modificado": entry.modified,
            }
            for entry in batch.entries
        ],
    }


def _from_json(batch_id: str, value: Any) -> Batch | None:
    """O lote gravado, ou None se algo nele não é o que esta ferramenta gravaria."""
    try:
        if not _ID.fullmatch(batch_id) or value["estado"] not in (RUNNING, DONE, UNDONE, LOST):
            return None
        created = datetime.fromisoformat(value["criado"])
        entries = tuple(
            _entry(batch_id, number, item) for number, item in enumerate(value["arquivos"], 1)
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return Batch(batch_id, created, value["estado"], entries) if entries else None


def _entry(batch_id: str, number: int, item: dict[str, Any]) -> Entry:
    folder, old, temporary, new = (item[key] for key in ("pasta", "atual", "provisorio", "novo"))
    numbers = [item[key] for key in ("volume", "identificador", "tamanho", "modificado")]
    # O nome antigo pode ser um que a ferramenta não daria, como CON.txt; só não pode sair da pasta.
    if (
        not os.path.isabs(folder)
        or any(type(number) is not int for number in numbers)
        or old in ("", ".", "..")
        or any(character in '/\\:\0<>"|?*' for character in old)
        or names.problem(new)
        or temporary != _temporary(batch_id, number, old)
    ):
        raise ValueError
    return Entry(Path(folder), old, temporary, new, *numbers)
