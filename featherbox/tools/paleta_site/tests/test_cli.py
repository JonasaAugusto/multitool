import io
import json
import sys

import httpx
import pytest

from .. import cli
from .test_fetch import page, resolver_for

HTML = '<title>Loja</title><link rel=stylesheet href="x.css"><style>a{color:#123456}</style>'


def site(request):
    if request.url.path == "/":
        return page(HTML)
    return page("b{color:red;font-family:Inter}", "text/css")


def run(*args, handler=site, resolver=None):
    return cli.main(
        list(args),
        resolver=resolver or resolver_for(),
        transport=httpx.MockTransport(handler),
    )


def no_network(request):
    raise AssertionError("não deveria usar a rede")


def test_formats(capsysbinary):
    assert run("exemplo.test") == 0
    out, err = capsysbinary.readouterr()
    text = out.decode("utf-8")
    assert text.startswith("Loja\nhttps://exemplo.test") and err == b""
    assert "#123456" in text and "#ff0000" in text and "Inter" in text
    assert run("exemplo.test", "--formato", "json") == 0
    data = json.loads(capsysbinary.readouterr().out)
    assert {color["value"] for color in data["colors"]} == {"#123456", "#ff0000"}
    assert data["stylesheets"] == 1
    assert run("exemplo.test", "--formato", "css") == 0
    assert b"--cor-1: #123456;" in capsysbinary.readouterr().out


def test_roles_in_text_and_css(monkeypatch, capsys):
    def output(css, *args):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(css)))
        assert run("--arquivo", "-", *args, handler=no_network) == 0
        return capsys.readouterr().out

    css = b"body{background:#fff} :root{--primary:#06c}"
    assert (
        "Papéis\n"
        "  fundo     #ffffff    fundo de body\n"
        "  texto     não identificado  sem indício suficiente no CSS\n"
        "  destaque  #0066cc    provável: variável --primary\n"
    ) in output(css)
    exported = output(css, "--formato", "css")
    assert "--papel-fundo: #ffffff;" in exported and "--papel-destaque: #0066cc;" in exported
    assert "--papel-texto" not in exported


def test_local_files_never_use_the_network(tmp_path, monkeypatch, capsys):
    html, css, other = (tmp_path / name for name in ("a.html", "a.css", "pagina.txt"))
    html.write_text(HTML, "utf-8-sig")
    css.write_text("a{color:red}", "utf-8")
    other.write_text(f"\n{HTML}", "utf-8-sig")
    for file, color in ((html, "#123456"), (css, "#ff0000"), (other, "#123456")):
        assert run("--arquivo", str(file), handler=no_network) == 0
        out, err = capsys.readouterr()
        assert color in out and ("não foram lidas: 1" in err) is (file != css)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"a{color:#654321}")))
    assert run("--arquivo", "-", handler=no_network) == 0
    assert "#654321" in capsys.readouterr().out


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://nas.local", "http://[64:ff9b::a00:1]/", "interno.test"]
)
def test_internal_addresses_are_refused(url, capsys):
    resolver = resolver_for({"interno.test": ["10.0.0.9"]})
    assert run(url, handler=no_network, resolver=resolver) == 1
    out, err = capsys.readouterr()
    assert out == "" and err == "Erro: Endereços locais ou privados são bloqueados.\n"


def test_warnings_go_to_stderr(capsys):
    def broken(request):
        return page(HTML) if request.url.path == "/" else httpx.Response(500)

    assert run("exemplo.test", handler=broken) == 0
    out, err = capsys.readouterr()
    assert "Aviso: Folha ignorada (exemplo.test)" in err and "Aviso" not in out
    assert run("exemplo.test", handler=lambda request: page("<p>x</p>")) == 0
    assert "Nenhuma cor" in capsys.readouterr().err


def test_existing_file_is_refused_before_the_download(tmp_path, capsys):
    target = tmp_path / "paleta.json"
    target.write_text("meu")
    args = ["exemplo.test", "--formato", "json", "--saida", str(target)]
    assert run(*args, handler=no_network) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert run(*args, "--substituir") == 0
    assert json.loads(target.read_bytes())["title"] == "Loja" and capsys.readouterr().out == ""


def test_missing_file_and_usage_errors(tmp_path, capsys):
    assert run("--arquivo", str(tmp_path / "nada.css"), handler=no_network) == 1
    assert capsys.readouterr().err.startswith("Erro: não foi possível ler")
    for args in ([], ["exemplo.test", "--arquivo", "a.css"], ["exemplo.test", "--formato", "x"]):
        with pytest.raises(SystemExit) as stop:
            run(*args)
        assert stop.value.code == 2
