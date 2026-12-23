"""Testes do extrator de paleta. Nenhum usa a rede: DNS e HTTP são simulados."""

import asyncio
import gzip
import json
import time

import httpx
import pytest
from PySide6.QtGui import QGuiApplication

from featherbox.tools.paleta_site import fetch, logic
from featherbox_kit.net import NetError, is_public, parse_url, resolve_host

PUBLIC = "93.184.216.34"


def resolver_for(table=None):
    calls = []

    async def resolve(host, port):
        calls.append(host)
        return (table or {}).get(host, [PUBLIC])

    resolve.calls = calls
    return resolve


def run(url, handler, **kwargs):
    kwargs.setdefault("resolver", resolver_for())
    return asyncio.run(fetch.extract(url, transport=httpx.MockTransport(handler), **kwargs))


class _Stream(httpx.AsyncByteStream):
    """Entrega em pedaços, como uma conexão de verdade (content= viria já lido)."""

    def __init__(self, body):
        self.body = body

    async def __aiter__(self):
        for start in range(0, len(self.body), 65536):
            yield self.body[start : start + 65536]


def page(body, content_type="text/html", **headers):
    if isinstance(body, str):
        body = body.encode()
    return httpx.Response(
        200, stream=_Stream(body), headers={"content-type": content_type, **headers}
    )


# -- endereços ----------------------------------------------------------------
@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.0.10",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1%3",
        "fc00::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "ff02::1",
        "nome",
    ],
)
def test_internal_addresses_are_not_public(address):
    assert not is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(address):
    assert is_public(address)


@pytest.mark.parametrize(
    "url",
    ["", "ftp://exemplo.test", "file:///etc/passwd", "http://u:p@exemplo.test", "a b", "http://"],
)
def test_rejected_urls(url):
    with pytest.raises(NetError):
        parse_url(url)


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://[::1]:8000/", "http://localhost", "http://2130706433/",
     "http://impressora.local", "http://[64:ff9b::7f00:1]/"],
)  # fmt: skip
def test_local_targets_blocked_with_real_resolver(url):
    def handler(request):
        raise AssertionError("não deveria requisitar")

    with pytest.raises(NetError):
        run(url, handler, resolver=resolve_host)


def test_any_private_address_blocks_the_name():
    resolver = resolver_for({"misto.test": [PUBLIC, "10.0.0.1"]})
    with pytest.raises(NetError, match="privado"):
        run("misto.test", lambda r: page("x"), resolver=resolver)


def test_connects_to_validated_ip_keeping_host_and_sni():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return page("<p>x</p>")

    resolver = resolver_for()
    run("https://exemplo.test:8443/a", handler, resolver=resolver)
    assert seen == [(PUBLIC, "exemplo.test:8443", "exemplo.test")]
    assert resolver.calls == ["exemplo.test"]  # uma consulta só: sem DNS rebinding

    seen.clear()
    run("http://exemplo.test", handler, resolver=resolver_for({"exemplo.test": ["2606:4700::1"]}))
    assert seen == [("2606:4700::1", "exemplo.test", "exemplo.test")]


@pytest.mark.parametrize(
    "location", ["http://interno.test/x", "http://127.0.0.1/", "file:///c:/x", "http://[",
     "http://impressora.local/", "http://nat64.test/", "http://[64:ff9b::a00:1]/"],
)  # fmt: skip
def test_redirect_is_revalidated(location):
    resolver = resolver_for({"interno.test": ["192.168.1.1"], "nat64.test": ["64:ff9b::a00:1"]})
    hits = []

    def handler(request):
        hits.append(request.url)
        return httpx.Response(302, headers={"location": location})

    with pytest.raises(NetError):
        run("exemplo.test", handler, resolver=resolver)
    assert len(hits) == 1


def test_redirect_loop_and_http_errors():
    with pytest.raises(NetError, match="demais"):
        run("exemplo.test", lambda r: httpx.Response(301, headers={"location": "/de-novo"}))
    with pytest.raises(NetError, match="404"):
        run("exemplo.test", lambda r: httpx.Response(404))
    with pytest.raises(NetError, match="image/png"):
        run("exemplo.test", lambda r: page(b"x", "image/png"))


def test_connection_failure():
    def handler(request):
        raise httpx.ConnectError("x", request=request)

    with pytest.raises(NetError, match="conectar"):
        run("exemplo.test", handler)


def test_size_limits():
    big = b"a" * (fetch.MAX_HTML_BYTES + 1)
    with pytest.raises(NetError, match="limite"):
        run("exemplo.test", lambda r: page(big))
    bomb = gzip.compress(b"a" * (50 * 1024 * 1024))
    with pytest.raises(NetError, match="limite"):
        run("exemplo.test", lambda r: page(bomb, **{"content-encoding": "gzip"}))
    with pytest.raises(NetError, match="compress"):
        run("exemplo.test", lambda r: page(b"x", **{"content-encoding": "br"}))
    small = gzip.compress(b"<style>a{color:#123456}</style>")
    result = run("exemplo.test", lambda r: page(small, **{"content-encoding": "gzip"}))
    assert result.colors[0].value == "#123456"


def test_total_size_is_shared_by_the_stylesheets(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_TOTAL_BYTES", 3 * 1024 * 1024)
    css = "a{color:red}".ljust(1024 * 1024)
    links = "".join(f'<link rel=stylesheet href="{i}.css">' for i in range(5))
    requested = []

    def handler(request):
        requested.append(request.url.path)
        return page(links) if request.url.path == "/" else page(css, "text/css")

    result = run("exemplo.test", handler)
    # Duas folhas inteiras; as outras não cabem no que sobra depois do HTML.
    assert result.stylesheets == 2 and len(result.warnings) == 3
    assert all("grande demais" in warning for warning in result.warnings)

    monkeypatch.setattr(fetch, "MAX_TOTAL_BYTES", len(links))
    requested.clear()
    result = run("exemplo.test", handler)
    assert requested == ["/"] and "Limite total" in result.warnings[0]


def test_blocked_stylesheets_are_reported():
    html = """<link rel=stylesheet href="http://impressora.local/a.css">
    <link rel=stylesheet href="data:text/css,a{}"><style>a{color:red}</style>"""
    hits = []

    def handler(request):
        hits.append(request)
        return page(html)

    result = run("exemplo.test", handler)
    assert len(hits) == 1 and result.colors[0].value == "#ff0000"
    assert len(result.warnings) == 1 and "privado" in result.warnings[0]


def test_total_timeout_and_partial_result():
    async def slow(request):
        if request.url.path.endswith(".css"):
            await asyncio.sleep(5)
        return page('<style>a{color:red}</style><link rel="stylesheet" href="x.css">')

    result = run("exemplo.test", slow, total_timeout=0.5)
    assert result.colors[0].value == "#ff0000"
    assert any("parcial" in w for w in result.warnings)

    async def stuck(request):
        await asyncio.sleep(5)

    started = time.monotonic()
    with pytest.raises(NetError, match="Tempo"):
        run("exemplo.test", stuck, total_timeout=0.3)
    assert time.monotonic() - started < 4


# -- extração -----------------------------------------------------------------
HTML = """<!doctype html><html><head><title> Meu   site </title>
<meta name="theme-color" content="#0a0">
<link rel="stylesheet" href="/estilo.css">
<link rel="stylesheet" href="data:text/css,a{}">
<link rel="stylesheet" href="http://interno.test/segredo.css">
<link rel="stylesheet"
 href="https://fonts.googleapis.com/css2?family=Inter:wght@400;700&family=Fira+Code">
<script>var x = "<style>a{color:#bada55}</style>";</script>
<style>/* #111111 comentado */ :root{--marca: #3366FF; --texto: var(--marca)}
#abc:hover{color: var(--texto)} .b{background:url("#fff.png") rgb(0 0 0 / 50%)}</style>
</head><body style="color: white; font-family: 'Open Sans', sans-serif">x</body></html>"""

CSS = """@import "outra.css";
@font-face{font-family:"Minha Fonte";src:url(a.woff2)}
h1{font: italic bold 12px/1.4 "Minha Fonte", serif; border:1px solid hsl(0 100% 50%)}
p{content:"#999999"; font-family: monospace; background-color: transparent}"""


def test_full_extraction():
    def handler(request):
        path = request.url.path
        if path == "/":
            return page(HTML)
        if path == "/estilo.css":
            return page(CSS, "text/css")
        if path == "/outra.css":
            return page("a{color:#3366ff}", "text/css")
        if path == "/css2":
            return page("@font-face{font-family:'Inter';src:url(i.woff2)}", "text/css")
        raise AssertionError(path)

    result = run("exemplo.test", handler, resolver=resolver_for({"interno.test": ["10.0.0.9"]}))
    colors = {c.value: c for c in result.colors}
    assert set(colors) == {"#3366ff", "#ffffff", "#00000080", "#ff0000"}
    assert colors["#3366ff"].contexts == {"variável": 2, "texto": 2}
    assert colors["#00000080"].contexts == {"fundo": 1}
    fonts = {f.name: f for f in result.fonts}
    assert set(fonts) == {"Minha Fonte", "Open Sans", "Inter", "Fira Code"}
    assert fonts["Minha Fonte"].declared and fonts["Minha Fonte"].count == 1
    assert fonts["Inter"].google and fonts["Inter"].declared
    assert result.variables == [("--marca", "#3366ff"), ("--texto", "#3366ff")]
    assert result.title == "Meu site" and result.theme_color == "#00aa00"
    assert result.stylesheets == 3
    assert any("interno.test" in w and "privado" in w for w in result.warnings)
    assert json.loads(logic.to_json(result))["variables"]["--marca"] == "#3366ff"
    exported = logic.to_css(result).decode()
    assert "--marca: #3366ff;" in exported and '"Minha Fonte"' in exported


def test_stylesheet_count_is_limited():
    requested = []

    def handler(request):
        requested.append(request.url.path)
        if request.url.path == "/":
            return page("".join(f'<link rel=stylesheet href="{i}.css">' for i in range(60)))
        return page("a{color:red}", "text/css")

    result = run("exemplo.test", handler)
    assert len(requested) == fetch.MAX_STYLESHEETS + 1
    assert result.stylesheets == fetch.MAX_STYLESHEETS and result.warnings


@pytest.mark.parametrize(
    "text,expected",
    [
        ("#FFF", "#ffffff"),
        ("#11223344", "#11223344"),
        ("#00000000", None),
        ("#12345", None),
        ("rgb(255, 0, 0)", "#ff0000"),
        ("rgba(100%, 0%, 0%, 0.5)", "#ff000080"),
        ("hsl(120deg, 100%, 25%)", "#008000"),
        ("hsl(0.5turn 100% 50%)", "#00ffff"),
        ("oklch(1 0 0)", "#ffffff"),
        ("oklch(62.8% 0.25768 29.23)", "#ff0000"),
        ("oklab(0 0 0)", "#000000"),
        ("rgb(var(--x) 0 0)", None),
        ("rgb(1e999 0 0)", None),
        ("rebeccapurple", "#663399"),
        ("nada", None),
    ],
)
def test_parse_color(text, expected):
    assert logic.parse_color(text) == expected


def test_hostile_input_is_fast_and_exports_stay_clean():
    hostile = [
        "/*" * 100_000,
        "a{color:" + "url(" * 100_000 + "}",
        "a{x:" + "var(--a," * 20_000 + "}",
        ":root{--a: var(--b) var(--b) var(--b);--b: var(--a) var(--a) var(--a)}a{color:var(--a)}",
        "a{font:" + "1px " * 50_000 + "}",
        "a{color: red !" + " " * 100_000 + "x}",
        "'" * 100_000,
    ]
    started = time.monotonic()
    for css in hostile:
        logic.analyze([css])
    assert time.monotonic() - started < 20
    result = logic.analyze(['a{font-family:"x\\";} body{display:none} */ <img>", serif}'])
    exported = logic.to_css(result).decode()
    assert "<" not in exported and exported.count("{") == 1 and exported.count("}") == 1


def test_charset():
    assert logic.decode("ação".encode("cp1252"), "windows-1252") == "ação"
    assert logic.decode(b'<meta charset="latin-1">\xe7', "").endswith("ç")
    assert logic.decode(b"abc", "rot13") == "abc"


# -- interface ----------------------------------------------------------------
def test_page(qtbot, tool_context, monkeypatch):
    ctx = tool_context("paleta_site")
    widget = ctx.app.registry.page_class("paleta_site")(ctx)
    qtbot.addWidget(widget)
    started = []

    def immediate(coroutine, on_done=None, on_error=None):
        started.append(1)
        try:
            result = asyncio.run(coroutine)
        except Exception as error:
            on_error(error)
        else:
            on_done(result)

    monkeypatch.setattr(ctx.app, "run_async", immediate)

    async def fake_extract(text):
        if "falha" in text:
            raise NetError("Endereço local ou privado bloqueado.")
        return logic.analyze(["a{color:#123456;font-family:'<b>F</b>'} :root{--c:#654321}"])

    monkeypatch.setattr(fetch, "extract", fake_extract)
    widget.apply_params({"url": "exemplo.test"})
    assert started == [] and not widget.export_button.isEnabled()
    widget.extract()
    assert widget.colors.rowCount() == 2 and widget.variables.rowCount() == 1
    assert widget.fonts.item(0, 0).toolTip() == ""
    widget.colors.selectRow(0)
    widget.copy_color()
    assert QGuiApplication.clipboard().text().startswith("#")
    assert ctx.files.pending() == []  # nada gerado sem pedir
    widget.export()
    artifact = ctx.files.pending()[0]
    assert artifact.name.endswith(".json") and widget.save_button.isEnabled()

    widget.url.setText("falha.test")
    widget.extract()
    assert "bloqueado" in widget.status.text() and widget.colors.rowCount() == 0
    assert widget.extract_button.isEnabled() and not widget.save_button.isEnabled()
    widget.url.setText("ftp://x")
    count = len(started)
    widget.extract()
    assert len(started) == count and "http" in widget.status.text()
