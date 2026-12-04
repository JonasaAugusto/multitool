"""Fixtures compartilhadas por tests/ e pelos testes dentro de cada ferramenta."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from featherbox.core.context import create_services  # noqa: E402
from featherbox.core.env import EnvConfig  # noqa: E402


class FakeProtector:
    """Substitui a DPAPI nos testes."""

    def protect(self, data: bytes) -> bytes:
        return b"fake:" + data[::-1]

    def unprotect(self, data: bytes) -> bytes:
        from featherbox.core.crypto import CryptoError

        if not data.startswith(b"fake:"):
            raise CryptoError("outro usuário")
        return data[5:][::-1]


def make_env(**values) -> EnvConfig:
    """EnvConfig isolado: ignora .env e variáveis do computador."""
    defaults = {
        "deepseek_api_key": "",
        "deepseek_base_url": "https://api.deepseek.com",
        "google_client_id": "",
        "google_client_secret": "",
    }
    return EnvConfig(_env_file=None, **{**defaults, **values})


@pytest.fixture
def make_services(tmp_path):
    created = []

    def factory(name: str = "dados", **env):
        services = create_services(tmp_path / name, protector=FakeProtector(), env=make_env(**env))
        created.append(services)
        return services

    yield factory
    for services in created:
        services.shutdown()


@pytest.fixture
def services(make_services):
    return make_services()


@pytest.fixture
def tool_context(services):
    return services.tool_context


class _FakeDeepSeek:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        self.status = 200
        self.reply = "resposta falsa"
        self.url = ""


@pytest.fixture
def fake_deepseek():
    """Servidor local que imita /chat/completions. Ajuste .reply e .status no teste."""
    state = _FakeDeepSeek()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            state.requests.append(json.loads(self.rfile.read(length)))
            state.headers.append(dict(self.headers))
            body = {
                "model": state.requests[-1]["model"],
                "choices": [{"message": {"content": state.reply}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 1},
            }
            data = json.dumps(body if state.status == 200 else {"error": "x"}).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield state
    server.shutdown()
    server.server_close()
