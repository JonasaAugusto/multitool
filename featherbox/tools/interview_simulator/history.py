"""Entrevistas guardadas a pedido, no armazenamento recebido.

Nada chama ``save`` sozinho: quem usa a ferramenta decide, a cada entrevista, se ela fica guardada.
"""

from __future__ import annotations

from typing import Any

from featherbox_kit.data import DataStore

from .logic import InputError, SavedInterview, from_record

COLLECTION = "entrevistas"


def save(data: DataStore, record: dict[str, Any]) -> str:
    """Guarda o que ``logic.to_record`` devolveu e devolve o id."""
    if from_record(record) is None:
        raise InputError("A entrevista não está em um formato que possa ser guardado.")
    return data.add(COLLECTION, record)


def saved(data: DataStore) -> list[tuple[str, SavedInterview]]:
    """Da mais nova para a mais antiga. O que não puder ser lido fica de fora, sem ser apagado."""
    read = [(item_id, from_record(value)) for item_id, value in data.items(COLLECTION)]
    return [(item_id, interview) for item_id, interview in reversed(read) if interview]


def unreadable(data: DataStore) -> int:
    """Quantos registros existem mas não aparecem em ``saved``."""
    return sum(from_record(value) is None for _, value in data.items(COLLECTION))


def remove(data: DataStore, item_id: str) -> None:
    data.remove(COLLECTION, item_id)


def clear(data: DataStore) -> int:
    """Apaga todas, inclusive as que não puderam ser lidas, e devolve quantas eram."""
    with data.transaction():
        found = data.items(COLLECTION)
        for item_id, _ in found:
            data.remove(COLLECTION, item_id)
    return len(found)
