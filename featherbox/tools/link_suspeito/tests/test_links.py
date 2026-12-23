"""Endereços fictícios, ou páginas públicas conhecidas usadas só como texto. Nada é aberto."""

import contextlib
import socket
import time
import unicodedata

import pytest

from .. import links
from ..findings import Finding, InputError, drop_hidden, has_bidi, merge, unlink, visible


@pytest.mark.parametrize(
    "char", ["\x1b", "\x00", "\n", "\x9b", "\u200b", "\u202e", "\u2066", "\ufeff", "\u3164", "\xa0"]
)
def test_what_does_not_show_becomes_a_mark(char):
    shown = visible(f"a{char}b")
    assert shown == f"a[U+{ord(char):04X}]b"
    assert has_bidi(char) == (char in "\u202e\u2066")


def test_visible_keeps_portuguese_and_lone_surrogates_do_not_break():
    assert visible("Ação à vista: açúcar, itaú") == "Ação à vista: açúcar, itaú"
    assert visible("\udcff") == "[U+DCFF]"
    decomposed = unicodedata.normalize("NFD", "ação")
    assert visible(decomposed) == decomposed


def test_visible_limits_stacked_accents_and_size():
    assert visible("a" + "\u0301" * 4) == "a\u0301\u0301[U+0301][U+0301]"
    assert visible("x" * 200) == "x" * 200
    assert visible("x" * 10_000_000) == "x" * 199 + "…"
    assert len(visible("\u202e" * 1000, 50)) <= 50


def test_drop_hidden_and_unlink():
    assert drop_hidden("ita\u200bu\u00ad.com") == "itau.com"
    assert unlink("HTTPS://a.com e http:\\\\b.com") == "hxxpS://a.com e hxxp:\\\\b.com"


def test_repetition_does_not_raise_the_level():
    http = [Finding("http", 1, "t", "e", f"site{i}") for i in range(30)]
    result = merge([*http, Finding("ip", 2, "t", "e", "1.2.3.4")])
    assert [(item.code, item.level) for item in result] == [("ip", 2), ("http", 1)]
    assert result[1].evidence == "site0 (e mais 29 ocorrências)"


# --- estrutura do endereço


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Qualquer tentativa de conexão ou consulta de nome derruba o teste."""

    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket, "socket", refuse)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    links._extractor.cache_clear()  # a lista de sufixos é relida com a rede fechada
    links.split_domain.cache_clear()


def levels(text: str) -> dict[str, int]:
    return {item.code: item.level for item in links.inspect(text).findings}


@pytest.mark.parametrize(
    ("text", "domain"),
    [
        ("http://banco.com.br.exemplo.xyz/entrar", "exemplo.xyz"),
        ("https://www.exemplo.com.br", "exemplo.com.br"),
        ("https://fulano.github.io/site", "fulano.github.io"),
        ("https://saude.sp.gov.br", "saude.sp.gov.br"),
        ("https://banco.com.br@exemplo.xyz/", "exemplo.xyz"),
        ("https:\\\\banco.com.br\\@exemplo.xyz", "banco.com.br"),  # o navegador vai ao primeiro
        ("exemplo.com:8080/x", "exemplo.com"),
        ("//exemplo.com", "exemplo.com"),
        ("https:exemplo.com", "exemplo.com"),
        ("https://exemplo\u3002com/", "exemplo.com"),
        ("https://\uff45xemplo.com/", "exemplo.com"),
        ("https://e%78emplo.com/", "exemplo.com"),
    ],
)
def test_real_domain(text, domain):
    assert links.inspect(text).domain == domain


@pytest.mark.parametrize(
    "text",
    [
        "  exemplo.com.br/a  ",
        "<https://exemplo.com.br/a>",
        "hxxps://exemplo[.]com[.]br/a",
        "hxxps[://]exemplo(.)com(.)br/a",
        "HTTPS://EXEMPLO.COM.BR/a",
        "https://exemplo.com.\r\n br/a".replace(" ", ""),
        "URL: https://exemplo.com.br/a",
    ],
)
def test_addresses_as_people_paste_them(text):
    report = links.inspect(text)
    assert (report.domain, report.findings) == ("exemplo.com.br", ())


@pytest.mark.parametrize(
    "text", ["2130706433", "http://0x7f.1", "http://[::1]", "http://0177.0.0.1"]
)
def test_disguised_internal_address(text):
    found = levels(text)
    assert (found["internal"], found["hidden_ip"]) == (2, 3)


@pytest.mark.parametrize(
    ("text", "code", "level"),
    [
        ("https://banco.com.br.exemplo.xyz", "domain_in_subdomain", 3),
        ("https://banco.com.br.acesso.exemplo.xyz", "domain_in_subdomain", 3),
        ("https://banco.com.br@exemplo.xyz", "user_info", 3),
        ("banco.com:senha@exemplo.xyz/a", "user_info", 3),
        ("www.banco.com.br@exemplo.xyz", "user_info", 3),
        ("http://8.8.8.8/x", "ip", 2),
        ("http://134744072/x", "hidden_ip", 3),
        ("http://[::ffff:8.8.8.8]/", "hidden_ip", 3),
        ("http://192.168.0.1/", "internal", 2),
        ("http://localhost:3000", "internal", 2),
        ("http://roteador.local", "internal", 2),
        ("http://intranet/", "internal", 2),
        ("http://exemplo.com", "not_encrypted", 1),
        ("https://exemplo.com:8443", "port", 1),
        ("https://exemplo.com:99999", "malformed", 2),
        ("https://exemplo..com", "malformed", 2),
        ("https://" + "a" * 64 + ".com", "malformed", 2),
        ("https://a.b.c.d.exemplo.com", "many_subdomains", 1),
        ("https://xn--exmplo-bva.com", "punycode", 1),
        ("https://e%78emplo.com", "encoded_host", 2),
        ("https://exemplo.com\\a", "backslash", 2),
        ("https:\\\\exemplo.com", "backslash", 2),
        ("https://bit.ly/abc", "shortener", 1),
        ("https://exemplo.com/baixar.exe?x=1", "executable", 2),
        ("https://exemplo.com/boleto.pdf.scr", "executable", 3),
        ("https://exemplo.com/?u=https%3A%2F%2Foutro.xyz%2Fa", "redirect", 1),
        ("https://exemplo.com/?u=https%253A%252F%252Foutro.xyz", "redirect", 1),
        ("https://exemplo.com/?u=//outro.xyz", "redirect", 1),
        ("javascript:alert(1)", "dangerous_scheme", 3),
        ("JaVa\nScRiPt:alert(1)", "dangerous_scheme", 3),
        ("data:text/html,<b>", "dangerous_scheme", 3),
        ("file:///C:/x", "dangerous_scheme", 3),
        ("search-ms:query=x", "app_scheme", 2),
        ("https://exemplo.com/a\u202egpj.exe", "hidden_text", 3),
        ("https://exem\u200bplo.com", "hidden_text", 2),
        ("https://exemplo.naoexiste", "unknown_suffix", 1),
        ("https://" + "a" * 3000 + "@exemplo.xyz", "too_long", 3),
    ],
)
def test_structure(text, code, level):
    assert levels(text)[code] == level


@pytest.mark.parametrize(
    "text",
    [
        "https://exemplo.com/?volta=https%3A%2F%2Floja.exemplo.com%2F",
        "https://exemplo.com:443/a.b/c.html?x=1#y",
        "https://exemplo.com/app.js",
        "https://ação.com.br/preço",
        "mailto:fulano@exemplo.com",
    ],
)
def test_ordinary_addresses_have_no_finding(text):
    assert levels(text) == {}


@pytest.mark.parametrize(
    "text", ["", "  ", "oi tudo bem", "banana", "fulano@exemplo.com", "\u200b"]
)
def test_what_is_not_an_address_is_refused(text):
    with pytest.raises(InputError):
        links.inspect(text)


def test_every_finding_explains_itself_without_raw_characters():
    for text in ("https://a\u202e.b@\x1b[31m127.1:9\\x.exe", "data:\x1b]8;;", "http://x\x9b.zz"):
        for item in links.inspect(text).findings:
            assert item.explanation.endswith((".", "!")) and item.title and item.evidence
            assert item.evidence.isprintable()


@pytest.mark.parametrize(
    "text",
    [
        "a" * 10_000_000,
        "https://" + "a." * 5_000_000,
        "https://" + "[" * 5_000_000,
        "https://exemplo.com/" + "%25" * 3_000_000,
        "https://xn--" + "a" * 5_000_000,
        "https://exemplo.com/?" + "=//" * 1_000_000,
        "https://" + "9" * 5_000_000,
        "https://exemplo.com:" + "9" * 5_000_000,
        "hxxp" * 1_000_000,
        " " * 5_000_000 + "x",
        "https://e" + "\u0301" * 5_000_000 + ".com",
    ],
)
def test_huge_input_is_fast(text):
    links.inspect("exemplo.com")  # carrega a lista fora da medida
    start = time.perf_counter()
    with contextlib.suppress(InputError):
        links.inspect(text)
    assert time.perf_counter() - start < 1


# --- letras parecidas e imitação de marca


@pytest.mark.parametrize(
    ("text", "code", "level"),
    [
        ("https://p\u0430ypal.com", "lookalike", 3),
        ("https://xn--pypal-4ve.com", "lookalike", 3),
        ("https://p\u0430ypal.com", "brand", 3),
        ("https://\u0430\u0440\u0440\u04cf\u0435.com", "lookalike", 3),  # tudo em cirílico
        ("https://ex\u0430mplo.com", "lookalike", 3),
        ("https://\u0131tau.com", "brand", 3),
        ("https://itau.com.br.exemplo.xyz", "brand", 2),
        ("https://itau.exemplo.xyz", "brand", 2),
        ("https://itau-seguranca.xyz", "brand", 2),
        ("https://itau_login.exemplo.xyz", "brand", 2),
        ("https://acessobradesco2026.com", "brand", 2),
        ("https://nubank.xyz", "brand", 2),
        ("https://1tau.com.br", "brand", 3),
        ("https://g00gle.com", "brand", 3),
        ("https://rnercadolivre.com", "brand", 3),
        ("https://caixa-atualizacao.com", "brand", 2),
        ("https://gov-br-multa.com", "brand", 2),
        ("https://gov.br.exemplo.xyz", "domain_in_subdomain", 3),
        ("https://caixa.gov.br-fgts.exemplo.com", "domain_in_subdomain", 3),
        ("https://detran.sp.gov.br.exemplo.xyz", "domain_in_subdomain", 3),
        ("https://correios.github.io", "brand", 2),
        ("https://itau-login.s3.amazonaws.com", "brand", 2),
        ("https://nubamk.com.br", "typo", 2),
        ("https://bardesco.com.br", "typo", 2),
        ("https://exemplo.xyz/itau/entrar", "brand", 1),
        ("https://exemplo.xyz/www.itau.com.br/", "brand", 1),
        ("https://sites.google.com/view/bradesco-acesso", "brand", 1),
    ],
)
def test_imitation(text, code, level):
    assert levels(text)[code] == level


@pytest.mark.parametrize(
    "text",
    [
        "https://www.itau.com.br/conta-corrente",
        "https://itaú.com.br",
        "https://banco.bradesco/html/classic/index.shtm",
        "https://www2.bancobrasil.b.br",
        "https://pagseguro.uol.com.br/",
        "https://google.fr",
        "https://www.caixa.gov.br",
        "https://caixadesom.com.br",
        "https://claro-e-escuro.com.br",
        "https://www.correio.com.br",
        "https://\u0441\u0431\u0435\u0440\u0431\u0430\u043d\u043a.\u0440\u0444",  # russo comum
        "https://m\u00fcnchen.de",
        "https://exemplo.com.br/noticias/itau-anuncia-lucro",
    ],
)
def test_legitimate_names_have_no_finding(text):
    assert levels(text) == {}


def test_each_brand_is_usable():
    for word, brand in links.BRANDS.items():
        assert word == word.lower() and word.isalnum() and brand.name
        for domain in brand.domains:
            assert links.imitation_findings(f"www.{domain}") == (), domain
    assert links.brand_in_text("Banco It\u0430\u00fa S.A.").name == "Itaú"
    assert links.brand_in_text("Maria Amazonas") is None


def test_only_confirmed_domains_vouch_for_a_brand():
    """ifood.com é uma página de anúncios de outro dono; serasaexperian.com não tem dono público."""
    for name in ("ifood.com", "serasaexperian.com"):
        assert not links.is_official(name)
    assert links.inspect("https://ifood.com/").findings
    for name in ("ifood.com.br", "serasaexperian.com.br", "m365.cloud.microsoft"):
        assert links.inspect(f"https://{name}/").findings == ()
