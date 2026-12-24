"""Máscara reversível e prévia do envio. Todos os dados daqui são fictícios."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time

import httpx
import pytest

from featherbox_kit import outgoing
from featherbox_kit.deepseek import DeepSeekClient
from featherbox_kit.outgoing import Integrity, Span, personal_spans, protect, sending

UUID4 = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
PIX_CODE = "00020126580014BR.GOV.BCB.PIX0136" + UUID4 + "5204000053039865802BR5903ANA6304A1B2"


def found(text: str) -> list[tuple[str, str]]:
    return [(span.kind, text[span.start : span.end]) for span in personal_spans(text)]


# -- dados pessoais ------------------------------------------------------------
@pytest.mark.parametrize(
    "kind,value",
    [
        ("CPF", "529.982.247-25"),
        ("CPF", "52998224725"),
        ("CPF", "529 982 247 25"),
        ("CPF", "529.982.247/25"),
        ("CPF", "529.982.247‑25"),  # hífen que não quebra linha
        ("CPF", "529982247-25"),
        ("CPF", "123.456.789-00"),  # com a pontuação, vale mesmo com o dígito errado
        ("CNPJ", "11.222.333/0001-81"),
        ("CNPJ", "11222333000181"),
        ("CNPJ", "11.222.333/0001-00"),
        ("CNPJ", "12.ABC.345/01DE-35"),
        ("CNPJ", "12ABC34501DE35"),
        ("EMAIL", "ana.souza+loja@exemplo.com.br"),
        ("EMAIL", "joão@correio.exemplo"),
        ("EMAIL", "ana%40exemplo.com"),
        ("EMAIL", "a" * 90 + "@exemplo.com"),
        ("TELEFONE", "(11) 98765-4321"),
        ("TELEFONE", "+55 11 98765-4321"),
        ("TELEFONE", "+5511987654321"),
        ("TELEFONE", "11987654321"),
        ("TELEFONE", "11 9 8765 4321"),
        ("TELEFONE", "(011) 3456-7890"),
        ("TELEFONE", "(11)3456-7890"),
        ("TELEFONE", "98765-4321"),
        ("CEP", "01310-100"),
        ("CEP", "01.310-100"),
        ("CARTAO", "4111 1111 1111 1111"),
        ("CARTAO", "4111-1111-1111-1111"),
        ("CARTAO", "4111111111111111"),
        ("CARTAO", "3782 822463 10005"),
        ("PIX", UUID4),
        ("PIX", UUID4.upper()),
        ("PIX", PIX_CODE),
    ],
)
def test_finds_brazilian_formats(kind, value):
    for before, after in (
        ("", ""),
        ("🎉 é ", " fim"),
        ('{"', '": 1}'),  # chave de dicionário
        ("[('", "', 2)]"),
        ("linha\r\n", "\r\n"),
        ("(", ")."),
    ):
        assert found(before + value + after) == [(kind, value)]


def test_zip_code_without_hyphen_needs_the_word():
    assert found("CEP: 01310100") == [("CEP", "01310100")]
    assert found("lote 01310100") == []


def test_random_pix_key_of_another_version_needs_the_word():
    key = "123e4567-e89b-12d3-a456-426614174000"
    assert found(f"Chave Pix aleatória: {key}") == [("PIX", key)]


def test_number_before_the_data_does_not_hide_it():
    assert found("item 1234 4111 1111 1111 1111") == [("CARTAO", "4111 1111 1111 1111")]
    assert found("12 529 982 247 25") == [("CPF", "529 982 247 25")]


def test_invisible_character_does_not_hide_the_data():
    assert found("529.982\u200b.247-25") == [("CPF", "529.982\u200b.247-25")]
    assert found("ana@\u00adexemplo.com") == [("EMAIL", "ana@\u00adexemplo.com")]


def test_escaped_line_break_is_not_part_of_the_email():
    assert found(r"oi\nana@exemplo.com") == [("EMAIL", "ana@exemplo.com")]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "123.456",
        "2026-12-23",
        "2026-12-23 10:30:00",
        "20261223103000",
        "versão 1.2.3.4",
        "pedido 48213",
        "R$ 1.234.567,89",
        "4111 1111 1111 1112",
        "12345678900",
        "11222333000180",
        "0000 0000 0000 0000",
        "lodash@4.17.21",
        "@app.route e @ana",
        "123e4567-e89b-12d3-a456-426614174000",
        "3f786850e387550fdab836ed7e6dc881de23001b",
        "em uma boa casa 12",
        "palavras comuns escritas em linha reta 12",
    ],
)
def test_common_numbers_are_left_alone(text):
    assert found(text) == []


ADVERSE = [
    "a", "1", "1 ", "11", "9", "a@", "@a.", "a.", "a@a.a", "%40", "000201", "000201 6304", "cep",
    "pix", "cep ", "529.982.247-25 ", "ana@exemplo.com ", "(11) ", "+55", "1-", "4111 ", "\u200b",
    "1\u200b", "a1-", "ab ", UUID4, "3f2b8c1e-",
]  # fmt: skip


@pytest.mark.parametrize("piece", ADVERSE)
def test_personal_data_search_is_fast_with_adverse_text(piece):
    text = (piece * 100_000)[:100_000]
    begin = time.perf_counter()
    personal_spans(text)
    assert time.perf_counter() - begin < 2


def test_spans_are_in_order_and_do_not_cross():
    text = "ana@exemplo.com 529.982.247-25 (11) 98765-4321"
    assert personal_spans(text) == [
        Span(0, 15, "EMAIL"),
        Span(16, 30, "CPF"),
        Span(31, 46, "TELEFONE"),
    ]


# -- máscara e volta -----------------------------------------------------------
TOKEN = "gh" + "p_" + "Ficticio0" * 4
KEY = "\n".join(
    ("-----BEGIN" + " PRIVATE KEY-----", "Ficticio0" * 4, "-----END" + " PRIVATE KEY-----")
)
PERSONAL = "Ana <ana@exemplo.com>, CPF 529.982.247-25, (11) 98765-4321"


def marks(text: str) -> list[str]:
    return re.findall(r"\[\[[A-Z]+-[0-9a-f]{4}-\d+\]\]", text)


def test_values_leave_and_come_back():
    text = f"{PERSONAL}\r\nsenha=abc123 {TOKEN}\n{KEY}\nana@exemplo.com"
    sent = protect(text)
    for value in ("ana@", "529", "98765", "abc123", TOKEN, "PRIVATE", "Ficticio"):
        assert value not in sent.text
    assert sent.counts == {"EMAIL": 2, "CPF": 1, "TELEFONE": 1, "SENHA": 1, "TOKEN": 1, "CHAVE": 1}
    first, *_, last = marks(sent.text)
    assert first == last  # o mesmo e-mail, o mesmo marcador
    assert len(set(marks(sent.text))) == 6
    assert sent.restore(sent.text) == text
    assert sent.check(sent.text) == Integrity() and sent.check(sent.text).ok


def test_round_trip_of_random_texts():
    rng = random.Random(6)
    pieces = [
        "é", "🎉", "👩\u200d👧", " ", "\r\n", "\n", "[[", "]]", "[[EMAIL-ab12-1]]", "\u200b", "-",
        "1", "ana@exemplo.com", "bia@exemplo.com", "529.982.247-25", "52998224725",
        "(11) 98765-4321", "01310-100", "senha=abc123", 'token: "x1y2z3"', TOKEN, KEY, "@",
        UUID4, "\ud800",
    ]  # fmt: skip
    for _ in range(300):
        text = "".join(rng.choices(pieces, k=rng.randrange(40)))
        sent = protect(text)
        assert sent.restore(sent.text) == text
        assert sent.check(sent.text).ok
        for limit in (30, 60):
            parts = sent.parts(limit)
            assert "".join(part.text for part in parts) == sent.text
            assert "".join(part.restore(part.text) for part in parts) == text
            assert all(len(part.text) <= limit and part.check(part.text).ok for part in parts)


def test_many_values_are_never_swapped():
    """O marcador 1 não pode ser confundido com o 10, nem um valor com outro marcador."""
    emails = [f"pessoa{number}@exemplo.com" for number in range(150)]
    sent = protect(" ".join(emails))
    shuffled = marks(sent.text)
    random.Random(1).shuffle(shuffled)
    back = sent.restore(" ".join(shuffled)).split()
    assert sorted(back) == sorted(emails)
    assert back == [emails[int(mark[2:-2].rsplit("-")[-1]) - 1] for mark in shuffled]


def test_two_texts_in_the_same_request_do_not_mix(monkeypatch):
    codes = iter(["ab12", "ab12", "cd34"])
    monkeypatch.setattr(outgoing.secrets, "token_hex", lambda _size: next(codes))
    monkeypatch.setattr(outgoing, "_recent", outgoing.deque(maxlen=5))
    first, second = protect("ana@exemplo.com"), protect("bia@exemplo.com")
    reply = f"{second.text} e {first.text}"
    assert second.restore(first.restore(reply)) == "bia@exemplo.com e ana@exemplo.com"
    assert first.check(second.restore(reply)).ok


def test_data_as_dictionary_key():
    data = {"529.982.247-25": {"ana@exemplo.com": ["(11) 98765-4321", 1, None]}, "senha": "abc123"}
    sent = protect(json.dumps(data, ensure_ascii=False))
    assert "529.982" not in sent.text and "ana@" not in sent.text and "abc123" not in sent.text
    assert sent.restore_data(json.loads(sent.text)) == data


def test_restored_keys_never_overwrite_each_other():
    sent = protect("ana@exemplo.com")
    data = {sent.text: 1, "ana@exemplo.com": 2, 3: sent.text}
    assert sent.restore_data(data) == {sent.text: 1, "ana@exemplo.com": 2, 3: "ana@exemplo.com"}


def test_data_on_the_boundary_between_parts():
    text = "x" * 25 + " " + "ana.maria.de.souza@exemplo.com" + "y" * 3
    for limit in range(20, 60):
        parts = protect(text).parts(limit)
        assert not any("ana" in part.text or "exemplo" in part.text for part in parts)
        assert "".join(part.restore(part.text) for part in parts) == text
    joined = protect("\u200d" * 9 + "ana@exemplo.com").parts(20)
    assert sum(part.counts.get("EMAIL", 0) for part in joined) == 1
    with pytest.raises(ValueError, match="menor que um marcador"):
        protect(text).parts(5)


def test_part_only_restores_its_own_values():
    first, second = protect("ana@exemplo.com bia@exemplo.com").parts(20)
    assert first.restore(second.text) == second.text
    assert first.check(first.text + second.text).unknown == (second.text,)


def test_text_that_already_has_a_marker():
    text = "[[EMAIL-ab12-1]] ana@exemplo.com"
    sent = protect(text)
    assert "-ab12-2]]" not in sent.text
    assert sent.restore(sent.text) == text and sent.check(sent.text).ok


def test_text_with_every_short_code_gets_a_longer_one():
    every = " ".join(f"{number:04x}" for number in range(16**4))
    sent = outgoing._new_nonce(every)
    assert len(sent) > 4 and sent not in every


def test_changed_markers_are_reported_and_never_become_a_value():
    sent = protect("ana@exemplo.com 529.982.247-25")
    email, cpf = marks(sent.text)
    code = email.split("-")[1]
    for changed in (
        email.replace("EMAIL", "CORREIO"),
        email.replace("EMAIL", "e-mail"),
        email.replace("-1]]", "-7]]"),
        email[1:-1],
        email.replace("-", " - "),
        email.upper() if email.upper() != email else email.lower(),
        f"EMAIL-{code}-1",
    ):
        result = sent.check(f"{changed} {cpf}")
        assert result.missing == (email,) and not result.repeated, changed
        assert len(result.unknown) == 1 and code in result.unknown[0].lower(), changed
        assert "ana@" not in sent.restore(changed)
    assert sent.check(cpf) == Integrity(missing=(email,))
    assert sent.check(f"{email} {email} {cpf}") == Integrity(repeated=(email,))
    invented = "[[EMAIL-0a0b-1]]" if code != "0a0b" else "[[EMAIL-0a0c-1]]"
    assert sent.check(f"{sent.text} {invented}") == Integrity(unknown=(invented,))
    assert sent.restore(invented) == invented


def test_personal_false_still_hides_secrets():
    sent = protect(f"{PERSONAL} senha=abc123", personal=False)
    assert PERSONAL in sent.text and sent.counts == {"SENHA": 1}


def test_crossed_spans_leave_nothing_out():
    text = "fale com ana@exemplo.com hoje"
    sent = protect(text, extra=[Span(5, 12, "CODIGO"), Span(25, 29, "CODIGO")])
    assert re.fullmatch(r"fale \[\[EMAIL-\w+-1\]\] \[\[CODIGO-\w+-2\]\]", sent.text)
    assert sent.restore(sent.text) == text
    url = "postgres://ana:" + "p4ssw0rd" + "@db.exemplo.com/x"
    assert protect(url).counts == {"SENHA": 1}


@pytest.mark.parametrize("span", [(0, 0, "A"), (-1, 2, "A"), (0, 99, "A"), (0, 1, "a b")])
def test_invalid_extra_span_is_refused(span):
    with pytest.raises(ValueError, match="inválido"):
        protect("texto", extra=[Span(*span)])


def test_original_value_is_not_in_repr_or_log(caplog):
    caplog.set_level(logging.DEBUG)
    sent = protect(f"{PERSONAL} senha=abc123")
    logging.getLogger("teste").info("%s %r", sent, sent.parts(200))
    logging.getLogger("teste").info("%r", sent.check("[[X-0a0b-1]]"))
    for value in ("ana@exemplo.com", "529.982", "98765", "abc123"):
        assert value not in caplog.text


@pytest.mark.parametrize("piece", [*ADVERSE, "[[", "[[EMAIL-ab12-1]]", "senha=", "senha=abc123 "])
def test_mask_is_fast_with_adverse_text(piece):
    text = (piece * 100_000)[:100_000]
    begin = time.perf_counter()
    sent = protect(text)
    assert sent.check(sent.text).ok
    assert sent.restore(sent.text) == text
    assert time.perf_counter() - begin < 2


# -- prévia --------------------------------------------------------------------
def test_preview_is_exactly_what_the_service_receives():
    received = []

    def handler(request):
        received.append(json.loads(request.content)["messages"])
        choice = {"message": {"content": "ok"}, "finish_reason": "stop"}
        return httpx.Response(200, json={"choices": [choice]})

    sent = protect(f"{PERSONAL}\r\n\tsenha=abc123  🎉\n")
    messages = [{"role": "system", "content": "Regras."}, {"role": "user", "content": sent.text}]
    shown = sending([messages], [sent])
    client = DeepSeekClient(lambda: "chave", transport=httpx.MockTransport(handler))
    asyncio.run(client.chat(messages))
    assert received == [messages]
    assert shown.text.encode() == received[0][1]["content"].encode()
    assert shown.instructions == received[0][0]["content"]
    assert shown.masked == {"EMAIL": 1, "CPF": 1, "TELEFONE": 1, "SENHA": 1}
    assert shown.requests == 1
    for value in ("ana@", "529.982", "abc123"):
        assert value not in repr(shown)


def test_preview_of_several_requests():
    system = {"role": "system", "content": "a" * 10}
    parts = protect("ana@exemplo.com bia@exemplo.com").parts(20)
    requests = [[system, {"role": "user", "content": part.text}] for part in parts]
    requests[1].append({"role": "assistant", "content": "resposta anterior"})
    shown = sending(requests, parts)
    assert shown.text == (
        f"--- Pedido 1 de 2 ---\n{parts[0].text}\n\n"
        f"--- Pedido 2 de 2 ---\n{parts[1].text}\n\nresposta anterior"
    )
    assert shown.instructions == "a" * 10  # iguais aparecem uma vez, mas contam nos dois pedidos
    assert shown.masked == {"EMAIL": 2} and shown.requests == 2
    contents = [message["content"] for request in requests for message in request]
    assert shown.tokens == sum(map(outgoing.estimate_tokens, contents))


def test_preview_shows_what_was_not_protected():
    assert sending([[{"role": "user", "content": PERSONAL}]]).text == PERSONAL
    assert sending([]) == outgoing.Sending("", "", {}, 0, 0)
