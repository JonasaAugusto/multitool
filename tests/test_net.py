"""HTTPS: os clientes verificam pelo sistema e continuam recusando certificados inválidos.

Só usa um servidor local com autoridade de teste criada na hora; nada é instalado no Windows.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import ssl
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import truststore
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from featherbox.core.net import use_system_certificates
from featherbox.services.deepseek import DeepSeekClient, DeepSeekError

ROOT = Path(__file__).resolve().parents[1]
HOST = "servidor.teste"


def _certificates(folder: Path) -> tuple[Path, Path, Path]:
    """(autoridade, certificado do servidor, chave do servidor)."""
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Autoridade de teste")])

    def builder(subject, public_key):
        return (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(ca_name)
            .public_key(public_key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=2))
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
            )
        )

    usage = dict.fromkeys(
        (
            "digital_signature",
            "content_commitment",
            "key_encipherment",
            "data_encipherment",
            "key_agreement",
            "key_cert_sign",
            "crl_sign",
            "encipher_only",
            "decipher_only",
        ),
        False,
    )
    ca = (
        builder(ca_name, ca_key.public_key())
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .add_extension(x509.KeyUsage(**{**usage, "key_cert_sign": True, "crl_sign": True}), True)
        .sign(ca_key, hashes.SHA256())
    )
    names = [x509.DNSName(HOST), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    server = (
        builder(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)]), server_key.public_key())
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(x509.SubjectAlternativeName(names), False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(ca_key, hashes.SHA256())
    )
    paths = folder / "ca.pem", folder / "servidor.pem", folder / "servidor.key"
    paths[0].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths[1].write_bytes(server.public_bytes(serialization.Encoding.PEM))
    paths[2].write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return paths


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # o cliente recusar o certificado é o esperado


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *args):
        pass


@pytest.fixture
def https_server(tmp_path):
    use_system_certificates()
    ca, certificate, key = _certificates(tmp_path)
    # O truststore só serve ao lado cliente; o servidor de teste usa a classe original.
    original = sys.modules["truststore._api"]._original_SSLContext
    context = original(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    server = _Server(("127.0.0.1", 0), _Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{server.server_address[1]}", ca
    server.shutdown()
    server.server_close()


def test_services_enable_system_certificates(services):
    assert ssl.SSLContext is truststore.SSLContext
    assert isinstance(ssl.create_default_context(), truststore.SSLContext)
    use_system_certificates()  # idempotente


def test_enabling_does_not_load_network_libraries(tmp_path):
    script = (
        "import sys\n"
        "from conftest import FakeProtector, make_env\n"
        "from featherbox.core.context import create_services\n"
        "services = create_services(sys.argv[1], protector=FakeProtector(), env=make_env())\n"
        "loaded = [m for m in ('requests', 'urllib3', 'httpx', 'httplib2') if m in sys.modules]\n"
        "services.shutdown()\n"
        "assert not loaded, loaded\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "dados")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr


def test_httpx_uses_system_store_and_checks_the_name(https_server):
    import httpx

    url, ca = https_server

    async def get(name: str, **options) -> int:
        async with httpx.AsyncClient(trust_env=False, **options) as client:
            # Mesmo caminho da Paleta de site e do Resumidor: conecta no IP e informa o nome.
            response = await client.get(url, extensions={"sni_hostname": name})
            return response.status_code

    with pytest.raises(httpx.ConnectError, match="(?i)certificate|certificado|trust"):
        asyncio.run(get(HOST))
    trusted = ssl.create_default_context(cafile=ca)
    assert isinstance(trusted, truststore.SSLContext)
    assert asyncio.run(get(HOST, verify=trusted)) == 204
    with pytest.raises(httpx.ConnectError):
        asyncio.run(get("outro-nome.teste", verify=trusted))


def test_deepseek_client_refuses_untrusted_certificate(https_server):
    url, _ = https_server
    client = DeepSeekClient(lambda: "chave-de-teste", base_url=url)
    with pytest.raises(DeepSeekError):
        asyncio.run(client.chat([{"role": "user", "content": "oi"}]))


def test_drive_transport_refuses_untrusted_certificate(https_server):
    """httplib2 (API do Drive e renovação do token)."""
    import httplib2

    url, ca = https_server
    with pytest.raises(ssl.SSLError):
        httplib2.Http(timeout=10).request(url)
    response, _ = httplib2.Http(timeout=10, ca_certs=str(ca)).request(url)
    assert response.status == 204


def test_consent_transport_refuses_untrusted_certificate(https_server):
    """requests (troca do código de autorização do Google)."""
    import requests
    import urllib3.util.ssl_

    url, ca = https_server
    assert urllib3.util.ssl_.SSLContext is truststore.SSLContext
    session = requests.Session()
    session.trust_env = False
    with pytest.raises(requests.exceptions.SSLError):
        session.get(url, timeout=10)
    assert session.get(url, timeout=10, verify=str(ca)).status_code == 204


def test_code_never_disables_verification():
    forbidden = re.compile(
        r"verify\s*=\s*False|CERT_NONE|_create_unverified_context|"
        r"check_hostname\s*=\s*False|disable_ssl_certificate_validation\s*=\s*True"
    )
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("featherbox", "featherbox_kit")
        for path in (ROOT / folder).rglob("*.py")
        if forbidden.search(path.read_text("utf-8"))
    ]
    assert not offenders, offenders


def test_opening_without_warm_up_leaves_certificates_and_env_for_later(tmp_path):
    """O app abre a janela antes: as duas bibliotecas custam cerca de 0,1 s e só a rede as usa."""
    script = (
        "import ssl, sys\n"
        "from featherbox.core.context import create_services\n"
        "import featherbox.app\n"
        "late = ('truststore', 'pydantic_settings', 'dotenv')\n"
        "services = create_services(sys.argv[1], warm=False)\n"
        "early = [m for m in late if m in sys.modules]\n"
        "assert not early, early\n"
        "original = ssl.SSLContext\n"
        "context = services.tool_context(next(iter(services.registry.manifests)))\n"
        "import truststore\n"
        "assert original is not truststore.SSLContext\n"
        "assert ssl.SSLContext is truststore.SSLContext\n"
        "assert 'pydantic_settings' in sys.modules\n"
        "assert services.env.deepseek_base_url.startswith('https://')\n"
        "services.shutdown()\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "dados")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("first", ["env", "run_async", "page_context", "warm_up"])
def test_whatever_comes_first_warms_up(tmp_path, monkeypatch, first):
    from conftest import FakeProtector
    from featherbox.core import context as core_context
    from featherbox.core import net

    calls = []
    monkeypatch.setattr(net, "use_system_certificates", lambda: calls.append("certificados"))
    services = core_context.create_services(tmp_path, protector=FakeProtector(), warm=False)
    try:
        assert calls == []
        if first == "env":
            assert services.env.deepseek_base_url
        elif first == "run_async":
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(services.run_async(asyncio.sleep(0)))
            finally:
                asyncio.set_event_loop(None)
                loop.close()
        elif first == "page_context":
            services.page_context(next(iter(services.registry.manifests)))
        else:
            services.warm_up()
        services.warm_up()
        assert calls == ["certificados"]
    finally:
        services.shutdown()


def test_create_services_still_warms_up_by_default(tmp_path, monkeypatch):
    from conftest import FakeProtector, make_env
    from featherbox.core import context as core_context
    from featherbox.core import net

    calls = []
    monkeypatch.setattr(net, "use_system_certificates", lambda: calls.append("certificados"))
    services = core_context.create_services(tmp_path, protector=FakeProtector(), env=make_env())
    services.shutdown()
    assert calls == ["certificados"]


def test_unreadable_env_file_stops_an_eager_opening_but_not_the_window(tmp_path, monkeypatch):
    """Antes a leitura vinha antes da janela e o app nem abria; adiada, ela não pode travar tudo."""
    from conftest import FakeProtector
    from featherbox.core import context as core_context
    from featherbox.core import net

    monkeypatch.setattr(net, "use_system_certificates", lambda: None)
    monkeypatch.setattr("featherbox.core.env.install_dir", lambda: tmp_path / "programa")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    tmp_path.joinpath(".env").write_bytes(b"DEEPSEEK_API_KEY=\xff\xfe\x00abc\n")
    with pytest.raises(UnicodeDecodeError):
        core_context.create_services(tmp_path, protector=FakeProtector())
    services = core_context.create_services(tmp_path, protector=FakeProtector(), warm=False)
    try:
        services.warm_up()
        assert services.env.deepseek_api_key.get_secret_value() == ""
        assert services.resolve("deepseek_api_key") == ("", "")
    finally:
        services.shutdown()
