"""O que sai do computador e o que se aceita de volta. A IA é sempre simulada."""

import socket
import time

import pytest

from .. import ai_review, logic


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def email(body: str, subject: str = "Aviso", sender: str = "Ana <ana.lima@exemplo.xyz>"):
    return logic.analyze_email(
        f"From: {sender}\r\nSubject: {subject}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
        f"{body}".encode()
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("http://a.com/x?cpf=123&nome=Ana#sessao", "hxxp://a.com/x?cpf=…&nome=…#…"),
        ("https://ana:s3nha@a.com/", "hxxps://***@a.com/"),
        ("https://a.com/?ana@b.com", "hxxps://a.com/?…"),
        ("https://a.com/?" + "Zk9" * 9 + "=1", "hxxps://a.com/?…"),
        ("www.a.com/r?u=http://b.com/?t=1", "www.a.com/r?u=…"),
        ("a.com.br/entrar?token=abc", "a.com.br/entrar?token=…"),
        ("https://a.com/c/9f8e7d6c5b4a3f2e/ok", "hxxps://a.com/c/…/ok"),
        ("https://a.com/123e4567-e89b-12d3-a456-426614174000", "hxxps://a.com/…"),
        ("https://a.com/x;jsessionid=9A/y", "hxxps://a.com/x;…/y"),
        ("https://a.com/sair/ana%40b.com", "hxxps://a.com/sair/***%40b.com"),
        ("https://a.com/saque-fgts-2025/entrar.html", "hxxps://a.com/saque-fgts-2025/entrar.html"),
        ("http:\\\\a.com\\x?a=1", "hxxp:\\\\a.com\\x?a=…"),
        ("mailto:ana@b.com javascript:roubar(1)", "mailto:… javascript:…"),
        ("fale com ana.lima+x@b.com.br já", "fale com ***@b.com.br já"),
        ("CPF 123.456.789-09, fone (11) 98765-4321", "CPF #, fone (#"),
        ("cartão 4111 1111 1111 1111 e pedido 123456", "cartão # e pedido #"),
        (
            "em 23/12/2026, R$ 99,90, IP 192.168.10.200",
            "em 23/12/2026, R$ 99,90, IP 192.168.10.200",
        ),
    ],
)
def test_mask(text, expected):
    assert ai_review.mask(text) == expected


def test_link_is_prepared_with_the_local_findings_and_without_parameters():
    text = ai_review.prepare(
        logic.analyze_link("http://banco.com.br.exemplo.xyz/entrar?conta=998877&t=segredo")
    )
    assert text.startswith("Link: hxxp://banco.com.br.exemplo.xyz/entrar?conta=…&t=…\n")
    assert "Quem controla o link: exemplo.xyz" in text and "usado como disfarce" in text
    assert "998877" not in text and "segredo" not in text


def test_email_is_minimized():
    result = logic.analyze_email(
        b"From: Ana <ana.lima@exemplo.xyz>\r\nTo: vitima@casa.com\r\nSubject: Pedido 12345678\r\n"
        b"Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: text/html\r\n\r\n"
        b"<p>Oi, joao@casa.com</p><a href='http://x.top/a?id=joao'>veja</a>\r\n--b\r\n"
        b"Content-Type: application/pdf\r\nContent-Disposition: attachment; filename=boleto.pdf\r\n"
        b"\r\nCONTEUDO DO ANEXO\r\n--b--\r\n"
    )
    text = ai_review.prepare(result)
    for private in ("ana.lima", "joao", "vitima", "12345678", "CONTEUDO", "http://", "bytes"):
        assert private not in text
    for kept in ("***@exemplo.xyz", "hxxp://x.top/a?id=…", "boleto.pdf (application/pdf)"):
        assert kept in text
    assert text.endswith("Mensagem:\nOi, ***@casa.com veja")


def test_body_has_a_limit_and_can_be_given():
    result = email("palavra " * 5000)
    assert len(ai_review.prepare(result).partition("Mensagem:\n")[2]) == ai_review.MAX_BODY
    assert ai_review.prepare(result, "outro\u202e texto").endswith("Mensagem:\noutro[U+202E] texto")


@pytest.mark.parametrize(
    "piece", ["a.", "www.", "a@", "1 ", "1-/", "http://", "a.b/", "?a=", "x:", "%40", "a-", "é."]
)
def test_hostile_text_does_not_take_long(piece):
    started = time.perf_counter()
    ai_review.mask(piece * (20_000 // len(piece)))
    assert time.perf_counter() - started < 2


SECRETS = [
    ("oi\nsenha: Abc12345", "linha 2: senha ou token", "Abc12345"),
    ("sen\u200bha: Abc12345", "linha 1: senha ou token", "Abc12345"),
    ("x eyJhbGciOi.eyJzdWIiOi.c2VjcmV0", "linha 1: token JWT", "eyJzdWIiOi"),
]


@pytest.mark.parametrize(("text", "place", "secret"), SECRETS)
def test_secret_is_refused_without_being_shown(text, place, secret):
    with pytest.raises(ai_review.SecretFound) as stop:
        ai_review.check_outgoing(text)
    assert place in str(stop.value) and secret not in str(stop.value)


def test_secret_in_an_email_survives_the_preparation_and_is_refused():
    text = ai_review.prepare(email("Sua sen\u200bha: Abc12345"))
    with pytest.raises(ai_review.SecretFound):
        ai_review.check_outgoing(text)


def test_prepared_text_without_secrets_is_accepted():
    link = "https://a.com/?senha=Abc12345&token=Zk93jfkA"
    ai_review.check_outgoing(ai_review.prepare(logic.analyze_link(link)))
    ai_review.check_outgoing(ai_review.prepare(email(f"Entre em {link} e troque sua senha.")))


@pytest.mark.parametrize("text", ["", " \n", "a" * (ai_review.MAX_OUTGOING + 1)])
def test_empty_or_huge_text_is_refused(text):
    with pytest.raises(logic.InputError):
        ai_review.check_outgoing(text)
