"""Nenhum teste usa a internet. As senhas são fictícias ou públicas."""

import asyncio
import base64
import hashlib
import logging
import socket
import threading

import httpx
import pytest

from .. import logic

PASSWORD = "password"
PREFIX = "5BAA6"
SUFFIX = "1E4C9B93F3F0682250B6CF8331B7EE68FD8"
OTHER = "0" * 34 + "A"
FOUND = f"{OTHER}:9\r\n{SUFFIX}:3"
ABSENT = f"{OTHER}:9\r\n{SUFFIX}:0"


class Server:
    """Servidor local de verdade: guarda cada byte recebido, sem interpretar nada."""

    def __init__(self, answer: bytes, *, wait: bool = False) -> None:
        self.answer, self.wait = answer, wait
        self.received: list[bytes] = []
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.host = f"127.0.0.1:{self._socket.getsockname()[1]}"
        self.url = f"http://{self.host}/range/"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            data = b""
            with connection:
                connection.settimeout(5)
                try:
                    while b"\r\n\r\n" not in data and (chunk := connection.recv(65536)):
                        data += chunk
                    if data and not self.wait:
                        connection.sendall(self.answer)
                        connection.shutdown(socket.SHUT_WR)
                    while chunk := connection.recv(65536):  # um corpo enviado apareceria aqui
                        data += chunk
                except OSError:
                    pass  # o cliente desistiu da resposta
            if data:
                self.received.append(data)

    def close(self) -> list[bytes]:
        # Uma conexão vazia acorda o accept(); as anteriores já foram atendidas, em ordem.
        self._socket.settimeout(0.1)
        with socket.create_connection(self._socket.getsockname()):
            pass
        self._socket.close()
        self._thread.join(10)
        assert not self._thread.is_alive()
        return self.received


def http(body: str, status: str = "200 OK", headers: str = "") -> bytes:
    data = body.encode()
    return f"HTTP/1.1 {status}\r\nContent-Length: {len(data)}\r\n{headers}\r\n".encode() + data


@pytest.fixture
def serve(monkeypatch):
    """O proxy do computador, se houver, não entra no caminho do servidor local."""
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    servers = []

    def start(answer: bytes, **options) -> Server:
        servers.append(Server(answer, **options))
        return servers[-1]

    yield start
    for server in servers:
        if server._socket.fileno() != -1:
            server.close()


def check(server: Server, password: str = PASSWORD, **options) -> logic.Result:
    return asyncio.run(logic.check(password, base_url=server.url, **options))


def traces(password: str) -> list[str]:
    """Formas em que a senha ou mais do que o prefixo do hash poderiam aparecer."""
    data = password.encode()
    sha1 = hashlib.sha1(data)
    digest = sha1.hexdigest()
    return [
        password.lower(),
        data.hex(),
        base64.b64encode(data).decode().lower(),
        base64.b64encode(sha1.digest()).decode().lower(),
        digest[:6],
        digest[5:11],
        digest[-6:],
        hashlib.sha256(data).hexdigest()[:8],
        hashlib.md5(data).hexdigest()[:8],
    ]


def test_hash_is_split_in_prefix_and_rest():
    assert logic.split_hash(PASSWORD) == (PREFIX, SUFFIX)


def test_password_is_hashed_exactly_as_typed():
    variants = ("senha", " senha", "senha ", "Senha", "\u00e9", "e\u0301")
    assert len({logic.split_hash(text) for text in variants}) == len(variants)


@pytest.mark.parametrize("password", ["", "ficticia\ud800"])
def test_unusable_password_is_refused_without_repeating_it(password):
    with pytest.raises(logic.InputError) as caught:
        logic.split_hash(password)
    assert "ficticia" not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (f"{OTHER}:9\r\n{SUFFIX}:3", 3),
        (f"{SUFFIX.lower()}:3\n", 3),
        (f"{SUFFIX}:0\r\n{OTHER}:9", 0),
        (f"{OTHER}:9\r\n", 0),
    ],
)
def test_count_in(body, count):
    assert logic.count_in(body.encode(), SUFFIX) == count


@pytest.mark.parametrize(
    "body",
    [
        "",
        "\n",
        "<html>Entre na rede</html>",
        f"{OTHER}:9\r\n\r\n{OTHER}:9",
        f"{OTHER}:",
        f"{OTHER}:-1",
        f"{OTHER}:1,5",
        f"{OTHER[1:]}:1",
        f"{OTHER}:9\r\nerro",
        f"{SUFFIX}:3\r\nerro",
        f"\ufeff{OTHER}:9",
    ],
)
def test_strange_answer_is_an_error_not_an_absence(body):
    with pytest.raises(logic.ResponseError):
        logic.count_in(body.encode(), SUFFIX)


@pytest.mark.parametrize("password", [PASSWORD, "Fictícia nº 1 com espaço "])
def test_only_the_prefix_leaves_the_computer(serve, password):
    """Confere a requisição inteira, byte a byte: endereço, cabeçalhos e corpo."""
    server = serve(http(ABSENT))
    check(server, password)
    received = server.close()
    prefix = hashlib.sha1(password.encode()).hexdigest()[:5].upper()
    assert len(received) == 1
    head, body = received[0].split(b"\r\n\r\n", 1)
    request, *headers = head.decode("ascii").split("\r\n")
    assert request == f"GET /range/{prefix} HTTP/1.1"
    assert body == b""
    assert sorted(line.lower() for line in headers) == [
        "accept-encoding: identity",
        "accept: text/plain",
        "add-padding: true",
        "connection: keep-alive",
        f"host: {server.host}",
        "user-agent: featherbox",
    ]
    text = received[0].decode("latin-1").lower()
    assert not [trace for trace in traces(password) if trace in text]


def test_known_vector_asks_for_the_known_prefix(serve):
    server = serve(http(FOUND))
    assert check(server) == logic.Result(logic.State.FOUND, 3)
    assert server.close()[0].startswith(b"GET /range/5BAA6 HTTP/1.1\r\n")


def test_official_address_is_https_and_is_the_default():
    seen = []

    def answer(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=ABSENT)

    result = asyncio.run(logic.check(PASSWORD, transport=httpx.MockTransport(answer)))
    assert result.state is logic.State.NOT_FOUND
    assert seen == ["https://api.pwnedpasswords.com/range/5BAA6"]


@pytest.mark.parametrize("body", [ABSENT, f"{OTHER}:9", f"{OTHER}:0"])
def test_not_found(serve, body):
    assert check(serve(http(body))) == logic.Result(logic.State.NOT_FOUND)


def test_chunked_answer_is_accepted(serve):
    data = FOUND.encode()
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(data), data)
    server = serve(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunked)
    assert check(server).count == 3


HUGE = "\r\n".join([f"{OTHER}:9"] * (logic.MAX_BYTES // 39 + 1))


@pytest.mark.parametrize(
    "answer",
    [
        http(ABSENT, "429 Too Many Requests"),
        http(ABSENT, "503 Service Unavailable"),
        http(ABSENT, "404 Not Found"),
        http(ABSENT, "302 Found", "Location: /range/00000\r\n"),
        http(ABSENT, "206 Partial Content"),
        http("<html>Entre na rede do hotel</html>"),
        http(""),
        http(HUGE),
        http(ABSENT, headers="Content-Encoding: gzip\r\n"),
        http(ABSENT)[:-10],  # conexão cortada no meio
        b"HTTP/1.1 200 OK\r\n\r\n" + ABSENT.encode(),  # sem tamanho: pode estar cortada
        b"isto nao e HTTP\r\n\r\n",
        b"",
    ],
    ids=[
        "429", "503", "404", "302", "206", "html", "vazia", "gigante", "compactada", "cortada",
        "sem-tamanho", "nao-http", "muda",
    ],
)  # fmt: skip
def test_failure_is_unverified_and_never_not_found(serve, answer):
    server = serve(answer)
    result = check(server)
    assert result.state is logic.State.UNVERIFIED
    assert result.count == 0 and result.reason.endswith(".")
    assert PREFIX not in repr(result) and "range" not in repr(result)
    assert len(server.close()) == 1  # não segue o redirecionamento nem tenta de novo


def test_timeout_is_unverified(serve):
    result = check(serve(b"", wait=True), timeout=0.3)
    assert result.state is logic.State.UNVERIFIED and "demorou" in result.reason


def test_slow_drip_does_not_escape_the_timeout():
    class Drip(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                yield b"0"
                await asyncio.sleep(0.01)

    def answer(request):
        return httpx.Response(200, headers={"Content-Length": "99999"}, stream=Drip())

    transport = httpx.MockTransport(answer)
    result = asyncio.run(logic.check(PASSWORD, transport=transport, timeout=0.2))
    assert result.state is logic.State.UNVERIFIED and "demorou" in result.reason


def test_no_connection_is_unverified_without_the_address():
    def offline(request):
        raise httpx.ConnectError(f"falha em {request.url}", request=request)

    result = asyncio.run(logic.check(PASSWORD, transport=httpx.MockTransport(offline)))
    assert result.state is logic.State.UNVERIFIED
    assert "ConnectError" in result.reason and PREFIX not in result.reason


def test_empty_password_makes_no_request(serve):
    server = serve(http(ABSENT))
    with pytest.raises(logic.InputError):
        check(server, "")
    assert server.close() == []


@pytest.mark.parametrize("answer", [http(FOUND), http("erro", "503 X"), b""])
def test_nothing_about_the_password_is_logged(serve, caplog, answer):
    server = serve(answer)
    with caplog.at_level(logging.DEBUG):
        check(server)
    logged = "\n".join(f"{r.getMessage()} {r.args} {r.exc_text}" for r in caplog.records).lower()
    assert "range" not in logged and PREFIX.lower() not in logged
    assert not [trace for trace in traces(PASSWORD) if trace in logged]


def test_other_requests_are_still_logged_even_during_a_check(serve, caplog):
    ours, other = serve(http(FOUND)), serve(http("ok"))

    async def scenario():
        async with httpx.AsyncClient() as client:
            await asyncio.gather(
                logic.check(PASSWORD, base_url=ours.url), client.get(f"http://{other.host}/outro")
            )

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert "/outro" in caplog.text and any(r.name == "httpcore.http11" for r in caplog.records)
    assert PREFIX not in caplog.text


def test_every_logger_of_the_http_libraries_is_covered(serve):
    check(serve(http(FOUND)))
    names = [n for n in logging.root.manager.loggerDict if n.split(".")[0] in ("httpx", "httpcore")]
    loud = [n for n in names if isinstance(logging.root.manager.loggerDict[n], logging.Logger)]
    assert loud and not [n for n in loud if logic._not_ours not in logging.getLogger(n).filters]
