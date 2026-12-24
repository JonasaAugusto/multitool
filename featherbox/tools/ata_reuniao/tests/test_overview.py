"""Resumo único: só itens com prova, com prévia própria."""

import asyncio
import dataclasses

import pytest

from featherbox_kit.ai import AIResponseError, ChatResult

from .. import minutes, overview
from .test_export import RAWS, build, raw
from .test_minutes import USAGE, FakeAI

EMAIL = "ana" + "@exemplo.com.br"


def items(raws=RAWS, **options):
    return build(raws, **options)[0].items


def write(request, answer):
    client = FakeAI(lambda number, text: answer)
    return asyncio.run(overview.write(client, None, request)), client


def test_only_proven_items_are_sent_and_the_preview_is_what_goes():
    request = overview.prepare(items())
    result, client = write(request, {"resumo": "Fecharam com a Acme."})
    system, user = client.sent[0]
    shown = overview.preview(request)
    assert (user["content"], system["content"]) == (shown.text, shown.instructions)
    assert "Fechar com a Acme" in shown.text and "prazo: sexta" in shown.text
    assert "Rever o preço" not in shown.text  # sem prova
    assert result.text == "Fecharam com a Acme." and result.usage == USAGE and not result.warnings


def test_personal_data_goes_masked_and_comes_back():
    talk = f"[00:00:05] Fica decidido escrever para {EMAIL} hoje."
    found = items([raw("decisao", "Escrever", f"escrever para {EMAIL} hoje", 1)], text=talk)
    request = overview.prepare(found)
    sent = overview.preview(request)
    assert EMAIL not in sent.text and sent.masked == {"EMAIL": 1}
    mark = next(word for word in sent.text.split() if word.startswith("[[EMAIL"))
    assert EMAIL in write(request, {"resumo": f"Escrever para {mark}."})[0].text
    assert EMAIL in overview.preview(overview.prepare(found, personal=False)).text
    strange = mark.replace("-1]]", "-9]]")
    assert "marcador" in write(request, {"resumo": f"Ver {strange}"})[0].warnings[0]


def test_invented_number_gets_a_warning():
    result, _ = write(overview.prepare(items()), {"resumo": "São 47 contratos."})
    assert result.warnings == ("número que não está nos itens: 47",)


def test_nothing_to_summarize_is_refused():
    with pytest.raises(minutes.InputError, match="com prova"):
        overview.prepare(items(RAWS[2:]))
    long = dataclasses.replace(items()[0], text="a" * overview.MAX_CHARS)
    with pytest.raises(minutes.InputError, match="demais"):
        overview.prepare([long])


@pytest.mark.parametrize("answer", [{"resumo": ""}, {"resumo": 3}, [], {}])
def test_useless_answer_is_an_error_that_tells_the_cost(answer):
    with pytest.raises(AIResponseError) as error:
        write(overview.prepare(items()), answer)
    assert error.value.usage == USAGE


def test_cut_answer_is_refused():
    with pytest.raises(AIResponseError):
        write(overview.prepare(items()), ChatResult('{"resumo": "a"}', "", "length", USAGE))
