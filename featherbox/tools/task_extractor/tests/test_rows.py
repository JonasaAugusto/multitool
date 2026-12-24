import asyncio
from dataclasses import replace
from datetime import date

import pytest

from .. import logic, rows
from .test_logic import Reader, long_text

TODAY = date(2026, 1, 5)
COUNT = 400


def number(row):
    return int(row.task.source.split(":")[0].split()[1])


def partial(broken, count=COUNT):
    """Lista incompleta, com a parte ``broken`` sem resposta."""
    request = logic.prepare(long_text(count, "\n"), TODAY)
    received = {}
    extraction = asyncio.run(
        logic.extract(Reader(broken=[broken]), None, request, received=received)
    )
    assert extraction.missing == (broken - 1,)
    return request, received, extraction


def finish(request, received, current):
    extraction = asyncio.run(logic.extract(Reader(), None, request, received=received))
    return rows.complete(current, request, received, extraction.errors)


@pytest.mark.parametrize("broken", [1, 2, 3])
def test_missing_part_enters_in_place_without_repeating_the_border(broken):
    request, received, extraction = partial(broken)
    before = rows.start(extraction)
    after, complete = finish(request, received, before)
    assert [number(row) for row in after] == list(range(COUNT))
    assert complete.missing == () and complete.warnings == ()
    assert len({row.task.uid for row in after}) == COUNT
    kept = {number(row): row.task for row in before}
    for row in after:  # a mesma tarefa continua com a mesma identidade
        if number(row) in kept:
            assert row.task.uid == kept[number(row)].uid
            assert row.task.title == kept[number(row)].title


@pytest.mark.parametrize("broken", [1, 2, 3])
def test_everything_the_person_did_stays(broken):
    request, received, extraction = partial(broken)
    current = rows.start(extraction)
    for index, row in enumerate(current):  # mexe em todas, inclusive nas da divisa
        task = row.task
        if index % 4 == 0:
            current[index] = replace(row, task=logic.edit(task, "title", f"Meu {index}", TODAY))
        elif index % 4 == 1:
            current[index] = replace(row, deleted=True)
        elif index % 4 == 2:
            current[index] = replace(row, checked=False)
        else:
            task = replace(task, issues=("conferir",))
            current[index] = rows.Row(logic.confirm(task), task)
    mine = replace(rows.new_row("Minha"), checked=False)
    current.insert(5, mine)
    current.append(rows.new_row("Outra"))
    after, _ = finish(request, received, current)
    known = {row.task.uid for row in current}
    old = [row for row in after if row.task.uid in known]
    assert [replace(r, original=None, task=plain(r.task)) for r in old] == [
        replace(r, original=None, task=plain(r.task)) for r in current
    ]
    assert after[-1].task.title == "Outra"
    found = [number(row) for row in after if row.original]
    assert found == list(range(COUNT))  # a excluída não volta nem como nova


def plain(task):
    return replace(task, origins=())


def test_untouched_half_of_a_sentence_is_completed_and_the_edited_one_is_not():
    request, received = split_sentence()
    (row,) = rows.start(logic.collect(request, {0: received[0]}))
    assert row.task.title == "Enviar"
    (after,), _ = rows.complete([row], request, received)
    assert after.task.title == "Enviar o contrato" and after.task.uid == row.task.uid
    assert after.task.revision == 1 and not after.touched
    edited = replace(row, task=logic.edit(row.task, "title", "Mandar", TODAY))
    (after,), _ = rows.complete([edited], request, received)
    assert after == edited
    # devolver o texto ao que era também é uma decisão da pessoa
    back = replace(row, task=logic.edit(edited.task, "title", "Enviar", TODAY))
    assert rows.complete([back], request, received)[0] == [back]


def split_sentence():
    text = "x " * 7000
    request = logic.prepare(text, TODAY)
    start = request.parts[1].start
    sentence = "envie o contrato assinado "
    text = text[: start + 100] + sentence + text[start + 100 :]
    request = logic.prepare(text, TODAY)
    assert all(sentence in part.text for part in request.parts[:2])

    def reply(title, quote):
        return logic.Reply({"tarefas": [{"titulo": title, "trecho": quote}]})

    replies = {0: reply("Enviar", "envie o contrato")}
    replies[1] = reply("Enviar o contrato", "envie o contrato assinado")
    replies |= {index: logic.Reply({"tarefas": []}) for index in range(2, len(request.parts))}
    return request, replies


def test_limit_never_removes_what_is_on_the_list(monkeypatch):
    request, received, extraction = partial(2)
    current = [*rows.start(extraction), rows.new_row("Minha")]
    monkeypatch.setattr(logic, "MAX_TASKS", len(current) + 3)
    after, complete = finish(request, received, current)
    assert len(after) == len(current) + 3 and after[-1].task.title == "Minha"
    assert "de fora" in complete.warnings[-1]


def test_second_failure_keeps_the_reason_and_the_list():
    request, received, extraction = partial(2)
    current = rows.start(extraction)
    again = asyncio.run(logic.extract(Reader(broken=[1]), None, request, received=received))
    after, still = rows.complete(current, request, received, again.errors)
    assert after == current and still.missing == (1,) and "cortada" in still.warnings[0]
