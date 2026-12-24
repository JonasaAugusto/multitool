"""Papéis a partir de uma página servida por HTTP de verdade, neste computador."""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from .. import fetch
from .test_fetch import resolver_for

PAGE = """<title>Loja</title><link rel=stylesheet href=/base.css>
<link rel=stylesheet href=/desvio.css>
<link rel=stylesheet href=/enorme.css><link rel=stylesheet href=http://interno.test/x.css>"""
BASE = '@import "/cores.css"; body{background:var(--papel);color:#222}'
COLORS = ":root{--papel:#fdf6e3} a{color:#b58900}"
INTERNAL = "body{background:#f00;color:#0f0}"


class _Local(httpx.AsyncHTTPTransport):
    """Leva o IP público já validado pela ferramenta para o servidor de teste."""

    def __init__(self, port):
        super().__init__()
        self.port = port

    async def handle_async_request(self, request):
        assert request.url.host == "93.184.216.34", "conexão a um endereço não validado"
        request.url = request.url.copy_with(host="127.0.0.1", port=self.port)
        return await super().handle_async_request(request)


@pytest.fixture
def server():
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.headers["Host"], self.path))
            if self.path == "/desvio.css":
                self.send_response(302)
                self.send_header("Location", "http://interno.test/x.css")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = {"/": PAGE, "/base.css": BASE, "/cores.css": COLORS}.get(self.path, INTERNAL)
            if self.path == "/enorme.css":
                body += " " * fetch.MAX_CSS_BYTES
            self.send_response(200)
            self.send_header("Content-Type", "text/html" if self.path == "/" else "text/css")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body.encode())
            except OSError:
                pass  # a ferramenta desiste da folha grande demais

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1], asked
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def test_roles_come_only_from_allowed_stylesheets(server):
    port, asked = server
    resolver = resolver_for({"loja.test": ["93.184.216.34"], "interno.test": ["10.0.0.9"]})
    palette = asyncio.run(
        fetch.extract("http://loja.test/", resolver=resolver, transport=_Local(port))
    )
    assert [(role.color, role.sure) for role in palette.roles] == [
        ("#fdf6e3", True),
        ("#222222", True),
        ("#b58900", True),
    ]
    assert palette.stylesheets == 2 and len(palette.warnings) == 3
    assert {host for host, _ in asked} == {"loja.test"}
    assert "/x.css" not in {path for _, path in asked}
