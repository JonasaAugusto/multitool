"""Mensagens inventadas, montadas aqui mesmo. Marcas aparecem só como texto de comparação."""

import socket
import time

import pytest

from .. import links, message
from ..findings import InputError


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Qualquer tentativa de conexão ou consulta de nome derruba o teste."""

    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket, "socket", refuse)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    links._extractor.cache_clear()
    links.split_domain.cache_clear()


def mail(body: str | bytes = "Olá!", kind: str = "text/plain; charset=utf-8", **headers) -> bytes:
    """Mensagem crua; ``Reply_To="x"`` vira o cabeçalho Reply-To e None tira o cabeçalho."""
    fields = {"From": "Loja Exemplo <oi@exemplo.com.br>", "Subject": "Novidades", **headers}
    lines = [
        f"{key.replace('_', '-')}: {value}" for key, value in fields.items() if value is not None
    ]
    head = "\r\n".join([*lines, f"Content-Type: {kind}", "", ""]).encode()
    return head + (body if isinstance(body, bytes) else body.encode())


def levels(data: bytes) -> dict[str, int]:
    return {item.code: item.level for item in message.inspect(data).findings}


# --- remetente e autenticação


@pytest.mark.parametrize(
    ("headers", "code", "level"),
    [
        ({"From": '"suporte@itau.com.br" <x@exemplo.xyz>'}, "sender_name", 3),
        ({"From": "=?utf-8?B?c2FjQGJhbmNvLmNvbS5icg==?= <x@exemplo.xyz>"}, "sender_name", 3),
        ({"From": "Banco Itaú <aviso@gmail.com>"}, "sender_name", 2),
        ({"From": "=?iso-8859-1?Q?Ita=FA?= <aviso@exemplo.xyz>"}, "sender_name", 2),
        ({"From": "=?utf-8?Q?It=D0=B0=C3=BA?= <aviso@exemplo.xyz>"}, "sender_name", 2),
        ({"From": "Itaú <saude@prefeitura.sp.gov.br>"}, "sender_name", 2),  # conta invadida
        ({"From": "Microsoft <conta@outlook.com>"}, "sender_name", 2),
        ({"From": "Aviso <a@itau-seguranca.xyz>"}, "brand", 2),
        ({"From": "Aviso <a@xn--pypal-4ve.com>"}, "lookalike", 3),
        ({"From": "a@exemplo.com\r\nFrom: b@exemplo.com"}, "many_senders", 2),
        ({"From": None}, "no_sender", 1),
        ({"From": "\u202emoc.uati <a@exemplo.com>"}, "hidden_text", 3),
        ({"Reply_To": "golpe@gmail.com"}, "reply_to", 2),
        ({"Reply_To": "sac@outro.com.br"}, "reply_to", 1),
        ({"Return_Path": "<x@outro.xyz>"}, "return_path", 1),
        ({"Authentication_Results": "mx.exemplo; spf=fail x; dmarc=fail"}, "auth_fail", 2),
        ({"Authentication_Results": "mx.exemplo; dkim=fail\r\n (motivo)"}, "auth_fail", 1),
    ],
)
def test_sender(headers, code, level):
    assert levels(mail(**headers))[code] == level


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"From": "Itaú <aviso@itau.com.br>"},
        {"From": "Receita Federal <nao-responda@rfb.gov.br>"},
        {"From": "Caixa Econômica <aviso@mail.caixa.gov.br>"},
        {"From": "PagSeguro <aviso@pagseguro.uol.com.br>"},
        {"From": "Maria Amazonas <maria@gmail.com>"},
        {"From": '"Souza, Ana" <ana@exemplo.com.br>'},
        {"Reply_To": "sac@loja.exemplo.com.br", "Return_Path": "<b@em123.exemplo.com.br>"},
        {"Return_Path": "<bounce-1@sendgrid.net>"},
        {"Authentication_Results": "mx.exemplo; spf=pass; dkim=pass; dmarc=pass"},
    ],
)
def test_ordinary_sender_has_no_finding(headers):
    assert levels(mail(**headers)) == {}


def test_authentication_is_never_presented_as_proof():
    for value in (None, "mx; spf=pass; dkim=pass; dmarc=pass"):
        warnings = " ".join(message.inspect(mail(Authentication_Results=value)).warnings)
        assert "não prova" in warnings
    finding = message.inspect(mail(Authentication_Results="mx; dmarc=fail")).findings[0]
    assert "pode ser forjado" in finding.explanation


@pytest.mark.parametrize(
    "value",
    [
        "(" * 3000,
        '"' * 3000,
        "<" * 3000,
        "@" * 3000,
        "=?utf-8?B?" * 400,
        "=?utf-8?B?A?= <a@b.com>",
        "=?nao-existe?Q?=FF?= <a@b.com>",
        "=?punycode?Q?aaaa?= <a@b.com>",
        "a@b.com, c@d.com",
        "\x00\x1b[31m <a@b.com>",
        "a" * 1_000_000 + " <a@b.com>",
        "a," * 1_000_000,
        "a\r\n " * 100_000,
    ],
)
def test_broken_headers_do_not_break_the_analysis(value):
    start = time.perf_counter()
    fields = dict.fromkeys(("From", "Subject", "Reply_To", "Return_Path", "Content_Type"), value)
    report = message.inspect(mail(**fields))
    assert time.perf_counter() - start < 2
    assert (report.sender + report.subject).isprintable()


def test_raw_bytes_in_headers():
    data = "From: Jo\u00e3o <a@exemplo.com>\r\nSubject: a\u00e7\u00e3o\r\n\r\nx"
    for charset in ("latin-1", "utf-8"):
        report = message.inspect(data.encode(charset))
        assert (report.sender, report.subject) == ("João <a@exemplo.com>", "ação")


@pytest.mark.parametrize("data", [b"", b" \r\n", b"so um texto qualquer", b"\x89PNG\r\n\x1a\n\x00"])
def test_what_is_not_an_email_is_refused(data):
    with pytest.raises(InputError):
        message.inspect(data)


def nested(depth: int, filler: bytes = b"") -> bytes:
    head = b"From: a@exemplo.com\r\n"
    for index in range(depth):
        head += b'Content-Type: multipart/mixed; boundary="b%d"\r\n\r\n--b%d\r\n' % (index, index)
    return head + b"Content-Type: text/plain\r\n\r\nfim\r\n" + filler


def test_limits():
    with pytest.raises(InputError, match="25 MB"):
        message.inspect(b"From: a@b.com\r\n\r\n" + b"x" * message.MAX_BYTES)
    with pytest.raises(InputError, match="linhas"):
        message.inspect(b"From: a@b.com\r\n\r\n" + b"\n" * (message.MAX_LINES + 1))
    assert "too_complex" not in levels(nested(15))
    assert levels(nested(200))["too_complex"] == 2
    wide = b"--b\r\n\r\nx\r\n" * 1000
    assert levels(mail(wide, "multipart/mixed; boundary=b"))["too_complex"] == 2


def test_worst_accepted_size_ends_in_seconds():
    start = time.perf_counter()
    message.inspect(nested(19, b"--x\r\n" * 900_000))
    assert time.perf_counter() - start < 20
