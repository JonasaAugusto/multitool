"""A lista em que a pessoa trabalha: o que ela mexeu sobrevive à chegada das partes que faltavam."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from . import logic
from .logic import Extraction, Reply, Request, Task


@dataclass(frozen=True)
class Row:
    task: Task
    original: Task | None = None  # como veio da IA; None se a pessoa a criou
    checked: bool = True
    deleted: bool = False  # continua aqui para não voltar quando chegar o que faltou

    @property
    def touched(self) -> bool:
        return self.deleted or self.task != self.original


def start(extraction: Extraction) -> list[Row]:
    return [Row(task, task) for task in extraction.tasks]


def new_row(title: str = logic.NO_TITLE) -> Row:
    return Row(Task(title, uid=uuid.uuid4().hex))


def complete(
    rows: Sequence[Row],
    request: Request,
    replies: Mapping[int, Reply],
    errors: Mapping[int, str] | None = None,
) -> tuple[list[Row], Extraction]:
    """Põe em ``rows`` as tarefas de ``replies`` que ainda não estavam lá, na ordem do texto.

    Linha mexida, excluída ou criada pela pessoa fica exatamente como está. A que ninguém tocou pode
    ganhar o que a outra metade da frase dizia, com a mesma identidade.
    """
    full = logic.gather(request, replies, errors)
    current = list(rows)
    owners = {
        origin: index
        for index, row in enumerate(current)
        if row.original
        for origin in row.original.origins
    }
    added: dict[int, list[Row]] = {}  # posição na lista atual -> novas que entram antes dela
    room = logic.MAX_TASKS - sum(not row.deleted for row in current)
    left_out = 0
    place = 0  # depois da última tarefa já reconhecida
    for task in full.tasks:
        found = {owners[origin] for origin in task.origins if origin in owners}
        if found:
            place = max(found) + 1
            index = min(found)
            if len(found) == 1 and not current[index].touched:
                current[index] = _refreshed(current[index], task)
        elif room > 0:
            room -= 1
            added.setdefault(place, []).append(Row(task, task))
        else:
            left_out += 1
    result = []
    for index in range(len(current) + 1):
        result += [*added.get(index, ()), *current[index : index + 1]]
    warnings = full.warnings + ((logic.over_limit(left_out),) if left_out else ())
    return result, replace(full, warnings=warnings)


def _refreshed(row: Row, task: Task) -> Row:
    old = row.task
    same = replace(task, uid=old.uid, revision=old.revision)
    if replace(same, origins=old.origins) != old:
        same = replace(same, revision=old.revision + 1)
    return replace(row, task=same, original=same)
