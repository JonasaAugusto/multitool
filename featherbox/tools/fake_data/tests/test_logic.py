import asyncio
import csv
import io
import json
import re

import pytest

from featherbox_kit.ai import (
    AIConnectionError,
    AIError,
    AIResponseError,
    ChatResult,
    IncompleteError,
    Usage,
)

from .. import logic
from ..schema import TYPES, parse_schema, to_dict

EMAIL = "maria.real@" + "empresa.com.br"
FIELDS = [
    {"nome": "id", "tipo": "sequencia"},
    {"nome": "nome", "tipo": "nome"},
    {"nome": "email", "tipo": "email", "unico": True},
    {"nome": "valor", "tipo": "decimal", "minimo": 10, "maximo": 500},
]


def answer(fields=FIELDS, **extra):
    return json.dumps({"mensagem": "Clientes.", "campos": fields, "nao_atendido": [], **extra})


EMPTY = logic.Request([])
REPLY = answer(FIELDS[:2], mensagem="Dois leads.", quantidade=2)


class ChatOnly:
    """IA de outro projeto: só tem o método chat do protocolo AIClient."""

    def __init__(self, content, usage=None, finish_reason=""):
        self.result = ChatResult(content, usage=usage or Usage(), finish_reason=finish_reason)
        self.calls = []

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        self.calls.append((messages, model, json_mode, options))
        return self.result


def ask(prompt, content, conversation=None, **options):
    """Um pedido completo; devolve a resposta e tudo o que foi enviado à IA."""
    conversation = conversation or logic.Conversation()
    client = ChatOnly(content)
    request = logic.build_request(prompt, conversation)
    reply = asyncio.run(logic.generate(client, None, request, conversation, **options))
    sent = "\n".join(m["content"] for m in client.calls[0][0])
    conversation.remember(prompt, reply)
    return reply, sent


def start(count=400):
    conversation = logic.Conversation()
    ask("clientes", answer(quantidade=count), conversation, seed=5)
    return conversation


def test_a_short_answer_gives_all_the_records():
    reply, sent = ask("1000 clientes", answer(quantidade=1000))
    assert len(reply.records) == 1000 and reply.warnings == ()
    assert "JSON" in sent and "1000 clientes" in sent
    again = logic.regenerate(reply.schema, seed=reply.seed)
    assert again.records == reply.records


def test_quantity_of_the_user_wins():
    for wrong in (3, 0, 99_999, "x", None):
        reply, _ = ask("clientes", answer(quantidade=wrong), count=1000)
        assert len(reply.records) == 1000
    assert len(ask("clientes", answer())[0].records) == 10


@pytest.mark.parametrize("count", [0, -1, 10_001, True])
def test_bad_quantity_sends_nothing(count):
    client = ChatOnly(answer())
    with pytest.raises(logic.FakeDataError, match="10.000|a partir de 1"):
        asyncio.run(logic.generate(client, None, EMPTY, count=count))
    assert not client.calls


def test_quantity_above_the_limit_is_an_error_not_a_cut():
    with pytest.raises(logic.FakeDataError, match="limite é de 10.000"):
        ask("20 mil clientes", answer(quantidade=20_000))


@pytest.mark.parametrize(
    "prompt,count,warns",
    [
        ("1000 clientes", 100, True),
        ("1.000 clientes", 1000, False),
        ("2 mil clientes", 2000, False),
        ("clientes", 10, False),
        ("5 clientes de 18 a 60 anos", 5, False),
    ],
)
def test_warns_when_the_ai_chose_another_quantity(prompt, count, warns):
    reply, _ = ask(prompt, answer(quantidade=count))
    assert len(reply.records) == count
    assert bool(reply.warnings) == warns
    if warns:
        assert "entendeu que eram 100 registros" in reply.warnings[0]


EVERY = [
    {"nome": kind, "tipo": kind, "nulos": 20 if kind != "sequencia" else 0}
    for kind in TYPES
    if kind not in ("opcao", "modelo", "objeto", "lista")
] + [
    {"nome": "plano", "tipo": "opcao", "opcoes": ["a", "b", "c"]},
    {"nome": "codigo", "tipo": "modelo", "modelo": "{sequencia}-{nome}"},
    {"nome": "unica", "tipo": "inteiro", "minimo": 1, "maximo": 1000, "unico": True},
    {"nome": "dono", "tipo": "objeto", "campos": [FIELDS[1]]},
    {"nome": "itens", "tipo": "lista", "minimo": 0, "maximo": 3, "campos": [FIELDS[3]]},
]


def test_more_records_keep_the_first_ones():
    schema = parse_schema({"campos": EVERY})
    few = logic.regenerate(schema, 50, 7).records
    assert logic.regenerate(schema, 50, 7).records == few
    assert logic.regenerate(schema, 1000, 7).records[:50] == few
    assert logic.regenerate(schema, 50, 8).records != few


def test_more_records_than_unique_values_is_an_error():
    """A exceção: sem valores diferentes que cheguem, não há linhas novas nem um corte."""
    field = {"nome": "n", "tipo": "inteiro", "minimo": 1, "maximo": 5, "unico": True}
    schema = parse_schema({"campos": [field]})
    assert len(logic.regenerate(schema, 5, 7).records) == 5
    with pytest.raises(logic.FakeDataError, match="6 valores diferentes"):
        logic.regenerate(schema, 6, 7)


def test_same_seed_with_new_values_asked_is_a_warning():
    fields = [FIELDS[0], {**FIELDS[1], "manter": False}, *FIELDS[2:]]
    reply, _ = ask("outros nomes", answer(fields), start(20), seed=5)
    assert "podem se repetir" in reply.warnings[0]
    reply, _ = ask("outros nomes", answer(fields), start(20), seed=6)
    assert not any("repetir" in text for text in reply.warnings)


def test_adjustment_keeps_the_values_and_sends_none_of_them():
    conversation = start()
    before = conversation.records
    fields = [*({**item, "manter": True} for item in FIELDS), {"nome": "cidade", "tipo": "cidade"}]
    reply, sent = ask("adicione a cidade", answer(fields), conversation)
    assert [{k: v for k, v in r.items() if k != "cidade"} for r in reply.records] == before
    assert len(reply.records) == 400 and all(r["cidade"] for r in reply.records)
    for record in before:
        assert record["nome"] not in sent and record["email"] not in sent
    assert "sequencia" in sent and "clientes" in sent and "adicione a cidade" in sent
    assert reply.warnings == ()


def test_unchanged_fields_stay_even_if_the_ai_forgets_to_say():
    conversation = start(20)
    before = conversation.records
    changed = {"nome": "valor", "tipo": "inteiro", "minimo": 1000, "maximo": 2000}
    reply, _ = ask("valor inteiro", answer([*FIELDS[:3], changed]), conversation)
    assert [r["email"] for r in reply.records] == [r["email"] for r in before]
    assert all(r["valor"] >= 1000 for r in reply.records)
    assert reply.warnings == ("Colunas com valores novos: valor.",) and reply.seed == 5


def test_new_values_can_be_asked_for_the_same_field():
    conversation = start(20)
    before = conversation.records
    fields = [FIELDS[0], {**FIELDS[1], "manter": False}, *FIELDS[2:]]
    reply, _ = ask("outros nomes", answer(fields), conversation)
    assert [r["nome"] for r in reply.records] != [r["nome"] for r in before]
    assert [r["email"] for r in reply.records] == [r["email"] for r in before]


def test_model_follows_the_column_that_changed():
    conversation = logic.Conversation()
    model = {"nome": "codigo", "tipo": "modelo", "modelo": "{n}-x"}
    ask("a", answer([{"nome": "n", "tipo": "sequencia"}, model]), conversation)
    changed = {"nome": "n", "tipo": "sequencia", "minimo": 500}
    reply, _ = ask("comece no 500", answer([changed, model]), conversation)
    assert reply.records[0] == {"n": 500, "codigo": "500-x"}


def test_new_field_inside_an_object_keeps_the_others():
    conversation = logic.Conversation()
    inner = {"nome": "nome", "tipo": "nome"}
    ask("a", answer([{"nome": "dono", "tipo": "objeto", "campos": [inner]}]), conversation)
    before = conversation.records
    fields = [{"nome": "dono", "tipo": "objeto", "manter": True, "campos": [inner, FIELDS[3]]}]
    reply, _ = ask("valor no dono", answer(fields), conversation)
    assert [r["dono"]["nome"] for r in reply.records] == [r["dono"]["nome"] for r in before]
    assert all(r["dono"]["valor"] for r in reply.records)


def test_what_is_left_out_is_reported():
    conversation = start()
    reply, _ = ask("só 300, sem valor", answer(FIELDS[:3], quantidade=300), conversation)
    assert len(reply.records) == 300
    assert reply.warnings == (
        "100 registros do conjunto anterior ficaram de fora.",
        "Colunas que saíram: valor.",
    )
    reply, _ = ask("mais 1", answer(FIELDS[:3], quantidade=299), conversation)
    assert "1 registro do conjunto anterior ficou de fora." in reply.warnings


def test_unmet_requests_and_ignored_options_are_warnings():
    fields = [{"nome": "x", "tipo": "inteiro", "soma": "y"}]
    reply, _ = ask("x", answer(fields, nao_atendido=["Somar as colunas", 3, ""]))
    assert reply.warnings[0] == "Não atendido: Somar as colunas"
    assert '"soma"' in reply.warnings[1] and len(reply.warnings) == 2


def test_subject_out_of_scope_gives_only_the_message():
    conversation = start(5)
    before = conversation.records
    reply, _ = ask("conte uma piada", answer([], mensagem="Só gero dados."), conversation)
    assert reply.message == "Só gero dados." and not reply.records and reply.schema is None
    assert conversation.records is before


def test_previous_values_are_not_sent():
    records = [{"nome": "Zuleica Real", "cpf": "529.982.247-25", "dados": {"obs": "vip-secreto"}}]
    conversation = logic.Conversation("dados", logic.load_records(json.dumps(records)))
    fields = [
        {"nome": "nome", "tipo": "nome", "manter": True},
        {"nome": "cpf", "tipo": "cpf", "manter": True},
        {
            "nome": "dados",
            "tipo": "objeto",
            "manter": True,
            "campos": [{"nome": "obs", "tipo": "texto"}],
        },
        {"nome": "uf", "tipo": "uf"},
    ]
    reply, sent = ask("adicione uf", answer(fields), conversation)
    for value in ("Zuleica", "529", "vip-secreto"):
        assert value not in sent
    assert {k: v for k, v in reply.records[0].items() if k != "uf"} == records[0]


def test_large_schema_is_refused_before_sending():
    choices = [f"{i:0400d}" for i in range(200)]
    reply, _ = ask("x", answer([{"nome": "x", "tipo": "opcao", "opcoes": choices}]))
    conversation = logic.Conversation("x", reply.records, reply.schema, reply.seed)
    with pytest.raises(logic.FakeDataError, match="nada foi enviado"):
        logic.build_request("mais", conversation)


def test_messages_isolate_everything_from_outside():
    first = logic.build_request("20 leads").messages
    assert [m["role"] for m in first] == ["system", "user"]
    nonce = first[1]["content"].split(">", 1)[0].rpartition("-")[2]
    assert len(nonce) == 16 and f"-{nonce}>" in first[0]["content"]
    second = logic.build_request("mais", start(3)).messages
    assert [m["role"] for m in second] == ["system", "user", "user"]
    assert "<esquema-atual-" in second[1]["content"] and "<pedido-inicial-" in second[1]["content"]
    assert "manter" not in second[1]["content"]


def test_example_of_the_instructions_is_a_valid_schema():
    text = logic._SYSTEM
    example = text[text.index('{"mensagem"') : text.index("\n\nTipos e opções")]
    schema = parse_schema(json.loads(example))
    assert schema.count == 1000 and not schema.notes
    assert len(logic.regenerate(schema).records) == 1000
    assert all(kind in text for kind in TYPES)


@pytest.mark.parametrize("prompt", ["", "   ", "x" * (logic.MAX_PROMPT_CHARS + 1)])
def test_rejects_bad_prompt(prompt):
    with pytest.raises(logic.FakeDataError):
        logic.build_request(prompt, logic.Conversation())


@pytest.mark.parametrize("data", [[], "x", {}, {"campos": "x"}, {"campos": {}}])
def test_rejects_unexpected_shape(data):
    with pytest.raises(logic.FakeDataError, match="formato esperado"):
        logic.parse_reply(data)


def test_ready_made_records_are_refused():
    with pytest.raises(logic.FakeDataError, match="registros prontos"):
        ask("x", '{"registros": [{"nome": "Ana"}]}')


def test_schema_file():
    schema = parse_schema({"campos": FIELDS, "quantidade": 30})
    text = logic.dump_schema(schema, 7)
    assert logic.load_schema(text) == (schema, 7)
    assert logic.load_schema(json.dumps(to_dict(schema)))[1] is None
    for bad in ("[", "[]", '{"campos": []}', "x" * 1_000_001, text.replace("7", '"7"', 1)):
        with pytest.raises(logic.FakeDataError):
            logic.load_schema(bad)


def test_csv_escapes_formulas_and_nested():
    records = [{"a": "=1+1", "b": {"c": 1}}, {"a": "-5", "d": None, "b": True}]
    rows = list(csv.reader(io.StringIO(logic.to_csv(records))))
    assert rows[0] == ["a", "b", "d"]
    assert rows[1] == ["'=1+1", '{"c": 1}', ""]
    assert rows[2] == ["-5", "true", ""]
    with pytest.raises(logic.FakeDataError):
        logic.export([], "csv")


def test_truncated_reply_has_hint():
    client = ChatOnly('{"campos": [', Usage(10, 5, 15), "length")
    with pytest.raises(IncompleteError, match="Peça menos campos") as caught:
        asyncio.run(logic.generate(client, "m", EMPTY))
    assert caught.value.usage == Usage(10, 5, 15)
    client = ChatOnly('{"campos": [', finish_reason="content_filter")
    with pytest.raises(IncompleteError) as caught:
        asyncio.run(logic.generate(client, "m", EMPTY))
    assert "menos campos" not in str(caught.value)


def test_refused_reply_still_tells_the_tokens():
    with pytest.raises(AIResponseError, match="formato esperado") as caught:
        asyncio.run(logic.generate(ChatOnly('{"x": 1}', Usage(10, 5, 15)), None, EMPTY))
    assert caught.value.usage == Usage(10, 5, 15) and isinstance(caught.value, logic.FakeDataError)


class Echo(ChatOnly):
    """Devolve, na mensagem e numa opção, o marcador que recebeu; ``change`` pode estragá-lo."""

    def __init__(self, change=lambda mark: mark):
        super().__init__("")
        self.change = change

    async def chat(self, messages, **options):
        mark = self.change(re.findall(r"\[\[[A-Z]+-\w+-\d+\]\]", messages[-1]["content"])[-1])
        fields = [{"nome": "contato", "tipo": "opcao", "opcoes": [mark]}]
        content = answer(fields, mensagem=f"Usei {mark}.", quantidade=3)
        self.result = ChatResult(content, model="deepseek-flash")
        return await super().chat(messages, **options)


def test_personal_data_goes_as_a_marker_and_comes_back():
    request = logic.build_request(f"clientes como {EMAIL}")
    assert EMAIL not in str(request.messages) and request.protected[0].counts == {"EMAIL": 1}
    reply = asyncio.run(logic.generate(Echo(), None, request))
    assert reply.message == f"Usei {EMAIL}." and reply.model == "deepseek-flash"
    # O valor volta, mas o gerador continua sem usar domínio de verdade.
    assert reply.records[0]["contato"] == "maria.real@example.com"
    assert not any("entendeu" in text or "marcador" in text for text in reply.warnings)
    assert EMAIL in str(logic.build_request(EMAIL, personal=False).messages)


def test_secrets_are_masked_even_without_the_personal_mask():
    secret = "sk-" + "a1B2" * 8
    request = logic.build_request(f"clientes, chave {secret}", personal=False)
    assert secret not in str(request.messages) and request.protected


def test_altered_marker_is_a_warning():
    reply = asyncio.run(
        logic.generate(Echo(str.lower), None, logic.build_request(f"clientes como {EMAIL}"))
    )
    assert "alterou o marcador" in reply.warnings[0] and len(reply.records) == 3


def test_adjustment_masks_the_first_prompt_and_the_texts_of_the_schema():
    phone = "11 98765-" + "4321"
    fields = [
        {"nome": "fone", "tipo": "opcao", "opcoes": [phone]},
        {"nome": "codigo", "tipo": "inteiro", "minimo": 11987654321, "maximo": 11987654399},
    ]
    conversation = logic.Conversation()
    ask(f"fale com {EMAIL}", answer(fields), conversation)
    before = conversation.records
    request = logic.build_request("mais 1", conversation)
    sent = str(request.messages)
    assert EMAIL not in sent and phone not in sent and "11987654321" in sent
    # A IA devolve o esquema como o recebeu: tudo é reconhecido como igual e mantido.
    schema = json.loads(sent_schema(request))
    client = ChatOnly(answer(schema["campos"], quantidade=11))
    reply = asyncio.run(logic.generate(client, None, request, conversation))
    assert reply.records[:10] == before and len(reply.records) == 11


def sent_schema(request):
    text = request.messages[1]["content"]
    return text[text.index("{") : text.rindex("}") + 1]


def test_generate_with_any_client():
    client = ChatOnly(REPLY, Usage(10, 5, 15))
    request = logic.build_request("2 leads")
    reply = asyncio.run(logic.generate(client, None, request))
    assert client.calls == [(request.messages, None, True, {})]
    assert [r["id"] for r in reply.records] == [1, 2]
    assert reply.message == "Dois leads." and reply.usage == Usage(10, 5, 15)


@pytest.mark.parametrize("content", ["{}", "[]", "null"])
def test_empty_json_keeps_the_message_of_the_tool(content):
    with pytest.raises(logic.FakeDataError, match="formato esperado"):
        asyncio.run(logic.generate(ChatOnly(content), None, EMPTY))


def test_other_ai_errors_pass_through():
    class Offline:
        async def chat(self, messages, **options):
            raise AIConnectionError("Sem conexão.")

    with pytest.raises(AIConnectionError, match="Sem conexão"):
        asyncio.run(logic.generate(Offline(), None, EMPTY))
    with pytest.raises(AIError, match="JSON válido"):
        asyncio.run(logic.generate(ChatOnly("não é json"), None, EMPTY))


def test_exported_json_can_be_loaded_again():
    records = [{"nome": "Ana", "tags": ["a", 1], "ativo": None}]
    assert logic.load_records(logic.export(records, "json").decode()) == records


@pytest.mark.parametrize(
    "text,expected",
    [
        ("nome;cidade", "JSON válido"),
        ('[{"a": NaN}]', "JSON válido"),
        ("[" * 100_000, "JSON válido"),
        ("[]", "lista de registros"),
        ('{"registros": []}', "lista de registros"),
        ('[{"a": 1}, {}]', "lista de registros"),
        (json.dumps([{"a": 1}] * (logic.MAX_RECORDS + 1)), "10.000"),
    ],
    ids=["csv", "nan", "profundo", "vazio", "objeto", "registro-vazio", "grande"],
)
def test_bad_previous_records(text, expected):
    with pytest.raises(logic.FakeDataError, match=expected):
        logic.load_records(text)
