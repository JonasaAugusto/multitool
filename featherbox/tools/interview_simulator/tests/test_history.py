import asyncio
import copy
import json

import pytest

from featherbox_kit.data import JsonData, MemoryData

from .. import history, logic
from .test_logic import FINAL, FIRST, NEXT, Script
from .test_scores import ANSWER, notes

CONTEXT = "contexto que não pode ser guardado"


def interview(theme="Vaga de suporte", finish=True):
    client = Script(FIRST, {**NEXT, "notas": notes()}, {**FINAL, "notas": notes()})
    talk = logic.Interview(theme, CONTEXT)

    async def run():
        await talk.start(client, None)
        await talk.answer(client, None, ANSWER)
        return await talk.finish(client, None) if finish else None

    return talk, asyncio.run(run())


@pytest.fixture(params=["memória", "arquivo"])
def data(request, tmp_path):
    return MemoryData() if request.param == "memória" else JsonData(tmp_path / "dados.json")


def test_save_and_read(data):
    talk, summary = interview()
    assert history.saved(data) == [] and not data.items(history.COLLECTION)  # nada sem pedido
    item_id = history.save(data, logic.to_record(talk, summary))
    [(found_id, saved)] = history.saved(data)
    assert found_id == item_id and saved.theme == "Vaga de suporte"
    assert saved.exchanges == tuple(talk.exchanges)
    assert saved.exchanges[0].question == FIRST["pergunta"] and saved.exchanges[0].answer == ANSWER
    assert saved.summary.scores == summary.scores and saved.summary.overview == summary.overview
    assert saved.when.tzinfo and abs((saved.when - talk.started_at).total_seconds()) < 1
    text = logic.render_saved(saved)
    assert ANSWER in text and "Bom começo." in text and text.count(logic.OPINION) == 2


def test_context_is_never_in_the_record():
    talk, summary = interview()
    record = json.dumps(logic.to_record(talk, summary), ensure_ascii=False)
    assert CONTEXT not in record and "contexto" not in record


def test_newest_first_remove_one_and_clear(data):
    ids = [history.save(data, logic.to_record(*interview(theme))) for theme in ("a", "b", "c")]
    assert [found.theme for _, found in history.saved(data)] == ["c", "b", "a"]
    history.remove(data, ids[1])
    history.remove(data, "não existe")
    assert [item_id for item_id, _ in history.saved(data)] == [ids[2], ids[0]]
    data.set("outra_coisa", 1)
    data.add(history.COLLECTION, {"versao": 99})
    assert history.clear(data) == 3
    assert not data.items(history.COLLECTION) and data.get("outra_coisa") == 1


def test_removed_text_leaves_the_file(tmp_path):
    data = JsonData(tmp_path / "dados.json")
    history.remove(data, history.save(data, logic.to_record(*interview())))
    assert "atendimento" not in data.path.read_text("utf-8")
    assert [path.name for path in tmp_path.iterdir() if "atendimento" in path.read_text()] == []


def test_incomplete_interview(data):
    talk, _ = interview(finish=False)
    history.save(data, logic.to_record(talk, None))
    [(_, saved)] = history.saved(data)
    assert saved.summary is None and "incompleta" in logic.render_saved(saved)
    with pytest.raises(logic.InputError):
        logic.to_record(logic.Interview("Vaga"), None)


def _paths(value, prefix=()):
    """Caminho de cada campo do registro, em qualquer nível."""
    pairs = value.items() if isinstance(value, dict) else enumerate(value)
    for key, item in pairs:
        if isinstance(value, dict):
            yield (*prefix, key)
        if isinstance(item, dict | list):
            yield from _paths(item, (*prefix, key))


def _changed(record, path, change):
    record = copy.deepcopy(record)
    target = record
    for key in path[:-1]:
        target = target[key]
    change(target, path[-1])
    return record


def test_missing_or_strange_field_is_ignored_and_kept(data):
    record = logic.to_record(*interview())
    good = history.save(data, record)
    broken = [_changed(record, path, dict.pop) for path in _paths(record)]
    broken += [
        _changed(record, path, lambda target, key: target.update({key: 12.5}))
        for path in _paths(record)
    ]
    broken += [{**record, "versao": version} for version in (2, 0, True, "1", 1.0)]
    broken += [{**record, "data": when} for when in ("ontem", "2026-12-24T10:00:00")]
    broken += [{**record, "perguntas": []}, "texto", 7, [], {}, [1]]
    assert all(logic.from_record(value) is None for value in broken)
    for value in broken[::12]:
        data.add(history.COLLECTION, value)
    assert [item_id for item_id, _ in history.saved(data)] == [good]
    assert history.unreadable(data) == len(broken[::12])
    assert len(data.items(history.COLLECTION)) == 1 + len(broken[::12])


@pytest.mark.parametrize("value", [11, -1, True, "7"])
def test_saved_score_outside_the_scale_is_refused(value):
    record = logic.to_record(*interview())
    record["avaliacao"]["notas"][0]["nota"] = value
    assert logic.from_record(record) is None
    with pytest.raises(logic.InputError):
        history.save(MemoryData(), record)


def test_unknown_extra_field_is_tolerated():
    assert logic.from_record({**logic.to_record(*interview()), "novo": 1})
