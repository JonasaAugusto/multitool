"""Mensagens inventadas, montadas aqui mesmo. Marcas aparecem só como texto de comparação."""

import base64
import quopri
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


# --- links do corpo


def page(body: str, **headers) -> bytes:
    return mail(body, "text/html; charset=utf-8", **headers)


@pytest.mark.parametrize(
    ("body", "code", "level"),
    [
        ('<a href="https://exemplo.xyz/a">www.banco.com.br</a>', "text_mismatch", 3),
        (
            "<A HREF=https://exemplo.xyz>Acesse <b>https://banco.com.br/x</b></A>",
            "text_mismatch",
            3,
        ),
        ('<a href="https://exemplo.xyz"><img alt="www.banco.com.br"></a>', "text_mismatch", 3),
        ('<a href="https://exemplo.xyz">www.ban\u200bco.com.br</a>', "text_mismatch", 3),
        ('<a title="a>b" href="https://exemplo.xyz">banco.com.br</a>', "text_mismatch", 3),
        ('<a href="&#104;ttps://exemplo.xyz">banco.com.br', "text_mismatch", 3),
        ('<base href="https://exemplo.xyz/"><a href="a">banco.com.br</a>', "text_mismatch", 3),
        ('<!--><a href="https://exemplo.xyz">banco.com.br</a>-->', "text_mismatch", 3),
        ('<a href="javascript:x()">abrir</a>', "dangerous_scheme", 3),
        ('<map><area href="http://127.1/"></map>', "hidden_ip", 3),
        ('<meta http-equiv="refresh" content="0; url=http://127.1/">', "hidden_ip", 3),
        ('<form action="https://exemplo.xyz"><input name=x></form>', "form", 2),
        ('<form><input type="Password"></form>', "form", 3),
        ("<script>location='https://exemplo.xyz'</script>", "script", 2),
        ('<a href="https://exemplo.xyz" x="' + "a" * 9000 + '">oi</a>', "huge_tag", 2),
    ],
)
def test_html_body(body, code, level):
    assert levels(page(body))[code] == level


@pytest.mark.parametrize(
    "body",
    [
        '<a href="https://click.exemplo.com.br/r?id=1">www.exemplo.com.br</a>',
        '<a href="https://www.exemplo.com.br/">Ver ofertas</a><a href="#topo">topo</a>',
        '<a href="mailto:oi@exemplo.com.br">oi@exemplo.com.br</a>',
        '<a href="https://exemplo.com.br/nota">nota.pdf</a>',
        '<img src="http://127.1/pixel.gif"><style>a{background:url(http://127.1)}</style>',
        '<!-- <a href="http://127.1">x</a> --><title><a href="http://127.1">x</a></title>',
        '<script type="application/ld+json">{"@type":"Order"}</script>',
        '<img src="data:image/png;base64,' + "A" * 50_000 + '">',
        "2 < 3 & 5 > 4",
    ],
)
def test_ordinary_html_has_no_finding(body):
    assert levels(page(body)) == {}


def test_tracked_link_of_a_newsletter_is_light():
    body = '<a href="https://u1.ct.sendgrid.net/ls/click?upn=x">www.exemplo.com.br</a>'
    assert levels(page(body)) == {"text_mismatch": 1}
    assert levels(page(body.replace("exemplo", "banco")))["text_mismatch"] == 3


@pytest.mark.parametrize(
    "charset", ["latin-1", "utf-8", "nao-existe", "punycode", "zlib", "utf-16"]
)
@pytest.mark.parametrize("encoding", ["8bit", "base64", "quoted-printable", "x-uuencode", "outra"])
def test_encodings_do_not_break(charset, encoding):
    text = "Acesse já http://127.1/ação e pronto"
    raw = text.encode("latin-1" if charset == "latin-1" else "utf-8")
    if encoding == "base64":
        raw = base64.encodebytes(raw)
    elif encoding == "quoted-printable":
        raw = quopri.encodestring(raw)
    kind = f"text/plain; charset={charset}"
    report = message.inspect(mail(raw, kind, Content_Transfer_Encoding=encoding))
    if encoding in ("8bit", "base64", "quoted-printable") and charset != "utf-16":
        assert [item.code for item in report.findings] == ["hidden_ip", "internal", "not_encrypted"]
        assert report.links == ("http://127.1/ação",)
    if charset in ("nao-existe", "punycode", "zlib"):
        assert any("codificação" in item for item in report.warnings)


def test_links_inside_nested_parts():
    inner = "Content-Type: multipart/alternative; boundary=c\r\n\r\n--c\r\n\r\nvazio\r\n--c\r\n"
    link = base64.b64encode(b'<a href="https://exemplo.xyz">www.banco.com.br</a>').decode()
    inner += f"Content-Type: text/html\r\nContent-Transfer-Encoding: base64\r\n\r\n{link}\r\n--c--"
    forwarded = f"Content-Type: message/rfc822\r\n\r\nFrom: b@exemplo.com\r\n{inner}"
    data = mail(f"--b\r\n{forwarded}\r\n--b--", "multipart/mixed; boundary=b")
    assert levels(data)["text_mismatch"] == 3


def test_link_limit():
    body = "\n".join(f"https://exemplo.com/{index}" for index in range(2000))
    report = message.inspect(mail(body))
    assert len(report.links) == message.MAX_LINKS
    assert any("500 links" in item for item in report.warnings)


HOSTILE = [
    "<a ",
    "<!--",
    "<![CDATA[",
    "<!",
    "<?",
    "</a",
    "<a href='",
    '<a href="x">',
    "<script>",
    "&",
    "&#",
    "<",
    "<a b=",
    "<style></",
    "<!--->",
    "<title>",
    "<a/",
    "<a x='y' ",
    '"',
    '="',
    "<a>",
    "<a href=x ",
    "www.",
    "http://",
    "a.",
    "&#9999999",
    "\u202e",
    "<form>",
    "=?",
    "<a href=http://",
    " ",
    "www.a@",
]


@pytest.mark.parametrize("piece", HOSTILE)
def test_hostile_html_ends_quickly(piece):
    text = piece * (message.MAX_TEXT // len(piece))
    links.inspect("exemplo.com")
    for data in (page(text), page(f"<a href='https://exemplo.xyz'>{text}</a>"), mail(text)):
        start = time.perf_counter()
        message.inspect(data)
        assert time.perf_counter() - start < 6


def test_giant_character_code():
    message.inspect(page("&#" + "9" * 10_000 + ";<a href='&#" + "9" * 5000 + ";'>x</a>"))


# --- pressão no texto e anexos


def with_file(
    disposition: str, kind: str = "application/octet-stream", text: str = "Segue"
) -> bytes:
    parts = f"--b\r\n\r\n{text}\r\n--b\r\nContent-Type: {kind}\r\n"
    parts += f"Content-Disposition: attachment; {disposition}\r\n"
    parts += "Content-Transfer-Encoding: base64\r\n\r\nTVqQAAMAAAAE\r\n--b--"
    return mail(parts, "multipart/mixed; boundary=b")


@pytest.mark.parametrize(
    ("data", "code", "level"),
    [
        (with_file('filename="boleto.exe"'), "attachment_program", 3),
        (with_file('filename="boleto.pdf.scr"'), "attachment_program", 3),
        (with_file('filename="boleto.pdf      .js"'), "attachment_program", 3),
        (with_file('filename="BOLETO.EXE. "'), "attachment_program", 3),
        (with_file("filename*=utf-8''boleto%2Eexe"), "attachment_program", 3),
        (with_file('filename="=?utf-8?B?Ym9sZXRvLmV4ZQ==?="'), "attachment_program", 3),
        (with_file("filename*0=bol; filename*1=eto.exe"), "attachment_program", 3),
        (with_file('filename="nota.pdf"', "application/x-msdownload"), "attachment_program", 3),
        (with_file('filename="a\u202efdp.exe"'), "attachment_name", 3),
        (with_file('filename="nota.docm"'), "attachment_macro", 2),
        (with_file('filename="entrar.html"', "text/html"), "attachment_page", 2),
        (with_file('filename="x.zip"', text="A senha do arquivo é 123"), "attachment_locked", 2),
        (mail("Último aviso: confirme sua senha e pague hoje"), "pressure", 1),
        (mail("Your account has been suspended. Verify your password"), "pressure", 1),
        (mail("Olá", Subject="=?utf-8?B?w5psdGltbyBhdmlzbw==?="), "pressure", 1),
    ],
)
def test_attachments_and_pressure(data, code, level):
    assert levels(data)[code] == level


@pytest.mark.parametrize(
    "data",
    [
        with_file('filename="nota.pdf"', "application/pdf"),
        with_file('filename="fotos.zip"', "application/zip"),
        with_file('filename="relatório.final.docx"'),
        with_file("filename*=nao-existe''a%FF.pdf"),
        with_file("filename="),
        mail("Nunca pedimos sua senha por e-mail. O boleto vence dia 10."),
    ],
)
def test_ordinary_attachments_and_text(data):
    assert levels(data) == {}


def test_attachment_is_listed_and_never_decoded(monkeypatch):
    original = message._Part.get_payload

    def get_payload(part, i=None, decode=False):
        assert not (decode and part.get_filename()), "decodificou o anexo"
        return original(part, i, decode)

    monkeypatch.setattr(message._Part, "get_payload", get_payload)
    report = message.inspect(with_file('filename="nota\x1b[31m.pdf"', "application/pdf"))
    assert report.attachments == ("nota[U+001B][31m.pdf (application/pdf, 0 KB)",)


@pytest.mark.parametrize("charset", ["punycode", "a\x00b", "zlib", "utf-7"])
def test_attachment_with_a_hostile_charset(charset):
    body = b"--b\r\nContent-Disposition: attachment; filename=a.pdf\r\n"
    body += f"Content-Type: text/plain; charset={charset}\r\n\r\n".encode()
    data = mail(body + b"\xffab-" * 100_000 + b"\r\n--b--", "multipart/mixed; boundary=b")
    start = time.perf_counter()
    assert message.inspect(data).attachments == ("a.pdf (text/plain, 390 KB)",)
    assert time.perf_counter() - start < 2


def test_ordinary_messages_stay_light():
    legitimate = page(
        "<p>Olá, Ana! Sua fatura chegou. Pague até dia 10.</p>"
        '<a href="https://click.exemplo.com.br/x?u=1">www.exemplo.com.br</a>'
        '<a href="http://exemplo.com.br/sair">Cancelar envio</a><img src="https://a.b/p.gif">',
        Return_Path="<b@amazonses.com>",
        Authentication_Results="mx; spf=pass; dkim=pass; dmarc=pass",
    )
    assert max(levels(legitimate).values()) == 1
    assert len(levels(legitimate)) < 3


def test_text_is_what_the_person_reads():
    html = "<p>Ol\u00e1,\u00a0se<b>n</b>ha:\u200b x</p>\r\n\r\n"
    html += "<style>a{}</style><p>tch\u202eau\x1b</p>"
    report = message.inspect(
        b"From: a@b.com\r\nContent-Type: text/html; charset=utf-8\r\n\r\n" + html.encode()
    )
    assert report.text == "Ol\u00e1, senha: x\ntchau"
    long = b"From: a@b.com\r\n\r\n" + b"palavra " * 100_000
    assert len(message.inspect(long).text) == message.MAX_SHOWN_TEXT
