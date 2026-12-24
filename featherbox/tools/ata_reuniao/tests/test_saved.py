"""A reunião guardada: volta igual, e dado estranho não derruba nada."""

import asyncio
import dataclasses
import json

import pytest

from featherbox_kit.data import JsonData, MemoryData

from .. import minutes, saved, transcript
from ..edits import Edit, Overview
from ..saved import Drafts, SavedError
from .test_minutes import FakeAI, item, reply

CUT = "Transcrição incompleta: vai só até 00:12:05 de 01:00:00."
TALK = "[00:00:01] Bom dia.\n[00:12:05] Então o João manda o contrato até sexta."
QUOTE = "o João manda o contrato até sexta"


def talk(**changes):
    return dataclasses.replace(transcript.parse(TALK, "reuniao.txt"), **changes)


def answered():
    request = minutes.prepare(talk())
    client = FakeAI(lambda number, text: reply(item("Mandar", QUOTE, 2, "tarefa")))
    asyncio.run(minutes.extract(client, None, request))
    return request


def test_text_file_keeps_the_warnings():
    cut = talk(warnings=(CUT, "Outro\naviso"))
    text = saved.to_file(cut)
    back = saved.from_text(text, "reuniao.txt")
    assert back.warnings == (CUT, "Outro aviso") and back.lines == cut.lines
    assert saved.is_cut(back) and not saved.is_cut(talk())
    assert saved.to_file(talk()) == f"{TALK}\n"  # sem aviso, só o texto


def test_notice_in_the_middle_is_speech():
    assert not saved.from_text(f"{TALK}\n# Aviso: alguém disse isto").warnings


def test_read_file(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(saved.to_file(talk(warnings=(CUT,))).encode("utf-8-sig"))
    assert saved.read_file(path).warnings == (CUT,)


def test_transcript_goes_to_json_and_back():
    marked = transcript.parse("[00:00:01 | Ana] Oi.\nSem hora.", "a.txt")
    for original in (marked, talk(warnings=(CUT,))):
        assert saved.unpack(json.loads(json.dumps(saved.pack(original)))) == original


@pytest.mark.parametrize("store", ["memory", "file"])
def test_everything_comes_back(tmp_path, store):
    data = MemoryData() if store == "memory" else JsonData(tmp_path / "dados.json")
    drafts = Drafts(data)
    assert not drafts.exists() and drafts.load() is None
    original = talk(warnings=(CUT,))
    drafts.start(original)
    assert drafts.title() == "reuniao.txt, até 00:12:05"
    drafts.review(f"{TALK} Certo.", ["João"])
    request = answered()
    drafts.answers(request, False)
    edits = {"a": Edit("Texto", "Ana", "hoje"), "b": Edit("x", removed=True)}
    drafts.changes(edits, Overview("Resumo", ("aviso",), True))
    draft = Drafts(data).load()
    assert draft.transcript == original and draft.text.endswith("Certo.")
    assert draft.names == ("João",) and draft.personal is False and not draft.problems
    assert draft.request.replies == request.replies and not draft.request.pending
    assert minutes.assemble(draft.request) == minutes.assemble(request)
    assert draft.edits == edits and draft.overview == Overview("Resumo", ("aviso",), True)
    drafts.clear()
    assert not drafts.exists() and drafts.load() is None


def test_program_that_died_leaves_a_warning():
    drafts = Drafts(MemoryData())
    drafts.start(talk(), running=True)
    found = drafts.load().transcript
    assert saved.is_cut(found) and "00:12:05" in found.warnings[0]
    drafts.start(talk())
    assert not drafts.load().transcript.warnings


def test_another_meeting_takes_the_place_of_the_first():
    drafts = Drafts(MemoryData())
    drafts.start(talk())
    drafts.review("velho", [])
    drafts.answers(answered(), True)
    drafts.start(talk(source="outra.txt"))
    draft = drafts.load()
    assert draft.transcript.source == "outra.txt" and "velho" not in draft.text
    assert draft.request is None


@pytest.mark.parametrize(
    "value",
    [
        3,
        [],
        {},
        {"lines": 3},
        {"lines": [[1, 2]]},
        {**saved.pack(talk()), "lines": [["a", 1, "b", ""]]},
    ],
)
def test_strange_meeting_is_an_error_but_can_be_deleted(value):
    data = MemoryData()
    data.set("reuniao", value)
    drafts = Drafts(data)
    assert drafts.exists() and drafts.title() == ""
    with pytest.raises(SavedError):
        drafts.load()
    drafts.clear()
    assert not drafts.exists()


@pytest.mark.parametrize("key", ["revisao", "respostas", "mudancas"])
@pytest.mark.parametrize(
    "value", [3, [], {}, {"edits": 1}, {"text": 1}, {"sent": 1, "replies": ""}]
)
def test_strange_extra_loses_only_itself(key, value):
    data = MemoryData()
    drafts = Drafts(data)
    drafts.start(talk())
    drafts.answers(answered(), True)
    data.set(key, value)
    draft = drafts.load()
    assert draft.transcript == talk() and len(draft.problems) == 1
    assert (draft.request is None) is (key == "respostas")


def test_answers_of_another_text_are_not_used():
    data = MemoryData()
    drafts = Drafts(data)
    drafts.start(talk())
    drafts.answers(answered(), True)
    changed = data.get("respostas")
    changed["sent"]["lines"][0][2] = "Outra coisa."
    data.set("respostas", changed)
    draft = drafts.load()
    assert draft.request is None and draft.problems
