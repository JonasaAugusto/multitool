"""As cinco ferramentas de segurança usadas em seguida no app: nenhum segredo sobra.

Cada segredo é um texto inventado e único. No fim, eles são procurados nos arquivos do app, no log
detalhado, nas pastas temporárias e no backup já decifrado. A rede, a área de transferência e a
sessão do Windows são simuladas.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from loguru import logger
from PIL import Image
from pypdf import PdfWriter
from PySide6.QtCore import QMimeData

from featherbox.core.crypto import Cipher, derive_key
from featherbox.core.log import setup_logging
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.tools.cofre_senhas import ui as vault_ui
from featherbox.tools.cofre_senhas.logic import KdfParams, Vault
from featherbox.tools.cofre_senhas.session import AutoLock
from featherbox.tools.cripto_arquivos import age_format
from featherbox.tools.cripto_arquivos import ui as crypto_ui
from featherbox.tools.limpa_metadados import ui as cleaner_ui
from featherbox.tools.link_suspeito import ui as link_ui
from featherbox.tools.senha_vazada import logic as leak_logic
from featherbox.ui import dialogs
from featherbox.ui.main_window import MainWindow
from featherbox_kit.qt.clipboard import SecretClipboard

RECOVERY = "recuperacao-ficticia-do-backup"
API_KEY = "chave-ficticia-da-ia"
SECRETS = {
    "senha-mestra": "mestra-inventada-Qx71",
    "senha-mestra errada": "errada-inventada-Rw82",
    "título": "Banco Inventado Zt93",
    "usuário": "fulana-inventada-Yp04",
    "senha guardada": "guardada-inventada-Lk15",
    "endereço": "https://banco-inventado-hj26.test/entrar",
    "notas": "códigos de recuperação inventados Gf37",
    "senha verificada": "verificada-inventada-Mn48",
    "senha do arquivo": "arquivo-inventada-Bv59",
    "senha errada do arquivo": "aberta-inventada-Cx60",
    "conteúdo do arquivo": "relatório confidencial inventado Ds71",
    "autora da foto": "autora-inventada-Aq82",
    "autora do PDF": "redatora-inventada-Ew93",
    "código do link": "codigo-inventado-Ui04",
    "destinatário": "ana-inventada-ok15@exemplo.test",
    "texto do e-mail": "Pague hoje a fatura inventada Pl26",
    "resposta da IA": "Pede pressa inventada Tr37",
    "chave da IA": API_KEY,
}
SECRETS["hash da senha verificada"] = (
    hashlib.sha1(SECRETS["senha verificada"].encode(), usedforsecurity=False).hexdigest().upper()
)
ONLY_WITH_CONSENT = "texto do e-mail"  # o único que a pessoa aprova enviar à IA


def forms(text: str) -> set[bytes]:
    """Como o texto pode estar gravado: puro, escapado em JSON ou em base64, em qualquer posição."""
    found = {text.encode(encoding) for encoding in ("utf-8", "utf-16-le", "utf-16-be")}
    found.add(json.dumps(text)[1:-1].encode())
    for shift in range(3):
        encoded = base64.b64encode(bytes(shift) + text.encode())
        found.add(encoded[4 if shift else 0 : -4])  # as pontas dependem dos vizinhos
    return found


def leaked(content: bytes) -> list[str]:
    return [name for name, text in SECRETS.items() if any(form in content for form in forms(text))]


def leaked_files(*folders: Path) -> dict[str, list[str]]:
    """Segredos por arquivo, no conteúdo ou no caminho."""
    found = {}
    for folder in folders:
        for path in folder.rglob("*"):
            content = path.read_bytes() if path.is_file() else b""
            if names := leaked(str(path.relative_to(folder)).encode() + b"\n" + content):
                found[str(path)] = names
    return found


class FakeClipboard:
    """No lugar da área de transferência do usuário."""

    def __init__(self) -> None:
        self.data: QMimeData | None = None

    def setMimeData(self, data: QMimeData) -> None:
        self.data = data

    def mimeData(self) -> QMimeData | None:
        return self.data

    def text(self) -> str:
        return self.data.text() if self.data else ""

    def clear(self) -> None:
        self.data = None


@pytest.fixture
def clipboard(monkeypatch):
    fake = FakeClipboard()

    def create(*args, **options):
        return SecretClipboard(*args, clipboard=fake, **options)

    for module in (vault_ui, crypto_ui):
        monkeypatch.setattr(module, "SecretClipboard", create)
    return fake


@pytest.fixture
def leak_server():
    """Imita o serviço de senhas vazadas e guarda o que recebeu."""
    received: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(f"{self.requestline}\n{self.headers}")
            body = f"{SECRETS['hash da senha verificada'][5:]}:42\r\n".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", received
    server.shutdown()
    server.server_close()


class ToLocal(httpx.AsyncHTTPTransport):
    """Leva o pedido feito ao serviço real para o servidor local."""

    def __init__(self, url: str) -> None:
        super().__init__()
        self.local = httpx.URL(url)

    async def handle_async_request(self, request):
        request.url = request.url.copy_with(
            scheme="http", host=self.local.host, port=self.local.port
        )
        return await super().handle_async_request(request)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def log_file(tmp_path):
    """Tudo o que o programa e as bibliotecas registram, sem nível mínimo."""
    path = tmp_path / "detalhado.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(0)
    yield path
    root.removeHandler(handler)
    root.setLevel(level)
    handler.close()
    setup_logging(None)


def photo(path: Path) -> None:
    exif = Image.Exif()
    exif[0x013B] = SECRETS["autora da foto"]
    Image.new("RGB", (40, 30), "red").save(path, exif=exif)


def document(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.add_metadata({"/Author": SECRETS["autora do PDF"]})
    writer.write(path)


def email(path: Path) -> None:
    lines = (
        "From: Cobrança <cobranca@exemplo.xyz>",
        f"To: {SECRETS['destinatário']}",
        "Subject: Fatura",
        "Content-Type: text/html; charset=utf-8",
        "",
        f"<p>{SECRETS['texto do e-mail']}, {SECRETS['destinatário']}</p>",
        f'<a href="http://exemplo.top/?id={SECRETS["código do link"]}">www.banco.com.br</a>',
    )
    path.write_bytes("\r\n".join(lines).encode())


@pytest.fixture
def folder(tmp_path):
    """Arquivos do usuário. São feitos antes do log, em que o próprio Pillow citaria a autora."""
    folder = tmp_path / "usuario"
    folder.mkdir()
    photo(folder / "foto.jpg")
    document(folder / "doc.pdf")
    email(folder / "golpe.eml")
    (folder / "relatorio.txt").write_text(SECRETS["conteúdo do arquivo"], "utf-8")
    return folder


class Session:
    """O app aberto, com o que o usuário faz em cada tela."""

    def __init__(self, window, services, loop, monkeypatch, folder: Path) -> None:
        self.window, self.services, self.loop = window, services, loop
        self.monkeypatch, self.folder = monkeypatch, folder

    def settle(self) -> None:
        """Espera os trabalhos das telas e entrega os resultados."""
        while tasks := self.services.running_tasks():
            self.loop.run_until_complete(asyncio.wait(tasks, timeout=60))
        self.loop.run_until_complete(asyncio.sleep(0))

    @contextmanager
    def failing(self, target, name: str, *secrets: str):
        """Troca uma função por outra que falha com os segredos na mensagem."""

        def broken(*args, **kwargs):
            raise RuntimeError(" ".join(SECRETS[secret] for secret in secrets))

        with self.monkeypatch.context() as patched:
            patched.setattr(target, name, broken)
            yield

    def vault(self, clipboard) -> None:
        page = self.window.open_tool("cofre_senhas")
        page.new_password.setText(SECRETS["senha-mestra"])
        page.new_repeat.setText(SECRETS["senha-mestra"])
        page.understood.setChecked(True)
        page.create_button.click()
        self.settle()
        assert page.vault.is_open
        page.title.setText(SECRETS["título"])
        page.username.setText(SECRETS["usuário"])
        page.item_password.setText(SECRETS["senha guardada"])
        page.url.setText(SECRETS["endereço"])
        page.notes.setPlainText(SECRETS["notas"])
        page.save_button.click()
        self.settle()
        assert page.status.text() == "Item salvo."
        page.copy_button.click()
        assert clipboard.text() == SECRETS["senha guardada"]

        with self.failing(Vault, "update", "senha guardada", "notas"):
            page.username.setText(f"{SECRETS['usuário']} 2")
            page.save_button.click()
            self.settle()
            assert "Algo deu errado" in page.status.text()
        page.lock_button.click()
        assert not page.vault.is_open
        page.password.setText(SECRETS["senha-mestra errada"])
        page.unlock_button.click()
        self.settle()
        assert not page.vault.is_open and "incorreta" in page.status.text()

    def leaked_password(self, url: str) -> None:
        page = self.window.open_tool("senha_vazada")
        page.transport = ToLocal(url)
        page.field.setText(SECRETS["senha verificada"])
        page.start.click()
        self.settle()
        assert "42 vezes" in page.status.text()
        with self.failing(leak_logic, "split_hash", "senha verificada"):
            page.field.setText(SECRETS["senha verificada"])
            page.start.click()
            self.settle()
            assert "RuntimeError" in page.status.text()

    def files(self, clipboard) -> None:
        source, sealed = self.folder / "relatorio.txt", self.folder / "relatorio.txt.age"
        opened = self.folder / "aberto.txt"
        page = self.window.open_tool("cripto_arquivos")

        def run(path: Path, target: Path, password: str) -> str:
            self.monkeypatch.setattr(dialogs, "ask_save_path", lambda *_: str(target))
            page.set_source(path)
            page.password.setText(SECRETS[password])
            page.confirmation.setText(SECRETS[password])
            page.understood.setChecked(True)
            page.copy_button.click()
            assert clipboard.text() == SECRETS[password]
            page.run_button.click()
            self.settle()
            return page.status.text()

        assert "Salvo e conferido" in run(source, sealed, "senha do arquivo")
        assert leaked(sealed.read_bytes()) == []
        run(sealed, opened, "senha errada do arquivo")
        assert not opened.exists()
        with self.failing(
            crypto_ui.logic, "save_decrypted", "senha do arquivo", "conteúdo do arquivo"
        ):
            assert "Erro inesperado" in run(sealed, opened, "senha do arquivo")
        assert "Salvo em" in run(sealed, opened, "senha do arquivo")
        assert opened.read_text("utf-8") == SECRETS["conteúdo do arquivo"]

    def metadata(self) -> None:
        clean = self.folder / "limpos"
        clean.mkdir()
        self.monkeypatch.setattr(dialogs, "ask_directory", lambda *_: str(clean))
        page = self.window.open_tool("limpa_metadados")
        page.add_files([self.folder / "foto.jpg", self.folder / "doc.pdf"])
        page.run_button.click()
        self.settle()
        assert "2 cópia(s) salva(s)" in page.status.text()
        assert len(list(clean.iterdir())) == 2 and leaked_files(clean) == {}
        with self.failing(cleaner_ui.logic, "clean", "autora da foto", "autora do PDF"):
            page.run_button.click()
            self.settle()
            assert "não foram salvos" in page.status.text()

    def suspect(self, requests: list) -> None:
        page = self.window.open_tool("link_suspeito")
        page.link.setText(f"http://exemplo.top/?id={SECRETS['código do link']}")
        page.run_button.click()
        self.settle()
        assert page.result.kind == "link"
        page.analyze_file(self.folder / "golpe.eml")
        self.settle()
        assert page.result.kind == "email"
        page.prepare_button.click()
        approved = page.outgoing.toPlainText()
        assert requests == [] and leaked(approved.encode()) == [ONLY_WITH_CONSENT]
        page.ai.run_button.click()
        self.settle()
        assert SECRETS["resposta da IA"] in page.opinion.text()
        (request,) = requests
        content = request["messages"][1]["content"]
        assert content.split("\n", 1)[1].rsplit("\n", 1)[0] == approved
        assert leaked(json.dumps(request).encode()) == [ONLY_WITH_CONSENT]
        with self.failing(link_ui.logic, "analyze_link", "código do link"):
            page.link.setText(f"http://exemplo.top/?id={SECRETS['código do link']}")
            page.run_button.click()
            self.settle()
            assert "Não foi possível concluir" in page.status.text()


def opened_backup(services) -> bytes:
    """O que lê quem tem o backup e a senha de recuperação, mas não a senha-mestra."""
    manager = BackupManager(services)
    manager.set_password(RECOVERY, n=2**12)
    exported = manager.export()
    assert leaked(exported) == []
    with zipfile.ZipFile(io.BytesIO(exported)) as archive:
        manifest = archive.read("manifest.json")
        kdf = json.loads(manifest)["kdf"]
        key = derive_key(RECOVERY, base64.b64decode(kdf["salt"]), n=kdf["n"])
        return manifest + Cipher(key).decrypt_bytes(archive.read("dados.enc"))


def test_the_search_finds_what_it_should(tmp_path):
    """Sem isto, a varredura passaria mesmo que não achasse nada nunca."""
    for name, text in SECRETS.items():
        encoded = [text.encode("utf-8"), text.encode("utf-16"), json.dumps(text).encode()]
        encoded += [base64.b64encode(bytes(n) + text.encode() + b"fim") for n in range(3)]
        for content in encoded:
            assert name in leaked(b"antes" + content + b"depois"), name
    (tmp_path / f"{SECRETS['usuário']}.txt").touch()
    assert list(leaked_files(tmp_path).values()) == [["usuário"]]
    assert leaked(b"nada aqui") == []


def test_secrets_of_the_five_tools_do_not_stay_anywhere(
    qtbot, monkeypatch, tmp_path, make_services, loop, folder, log_file, clipboard, leak_server,
    fake_deepseek,
):  # fmt: skip
    temporary = tmp_path / "temporarios"
    temporary.mkdir()
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temporary))  # vale também para os processos separados
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    monkeypatch.setattr(
        vault_ui.VaultPage, "params", KdfParams(memory_kib=65_536, iterations=3, lanes=4)
    )
    monkeypatch.setattr(vault_ui, "AutoLock", lambda: AutoLock(session=lambda: False))
    header = age_format._password_header
    monkeypatch.setattr(
        age_format, "_password_header", lambda key, password, _: header(key, password, 10)
    )
    fake_deepseek.reply = json.dumps(
        {"nivel": 2, "motivos": [SECRETS["resposta da IA"]], "perguntas": []}
    )
    url, received = leak_server

    services = make_services(deepseek_base_url=fake_deepseek.url)
    services.settings.set_secret("deepseek_api_key", API_KEY)
    setup_logging(services.paths.logs, console=False)
    for name in ("featherbox_kit", "featherbox.tools"):
        logging.getLogger(name).setLevel(1)  # o app só pede INFO
    sink = logger.add(log_file.with_name("app.log"), level=0, encoding="utf-8", diagnose=True)
    services.settings.update(login_enabled=False)
    window = MainWindow(services, AutoBackup(BackupManager(services)))
    window.allow_close = True
    qtbot.addWidget(window)
    window.show()
    app_folders = (services.paths.staging, services.paths.temp, services.paths.logs, temporary)

    session = Session(window, services, loop, monkeypatch, folder)
    for use in (
        lambda: session.vault(clipboard),
        lambda: session.leaked_password(url),
        lambda: session.files(clipboard),
        session.metadata,
        lambda: session.suspect(fake_deepseek.requests),
    ):
        use()
        assert leaked_files(*app_folders) == {}  # com a tela ainda aberta
        assert services.trash.list_pending() == []

    assert len(received) == 1 and SECRETS["hash da senha verificada"][:5] in received[0]
    assert leaked(received[0].encode()) == []
    backup = opened_backup(services)
    assert b"featherbox-cofre" in backup  # o cofre foi junto, cifrado
    assert leaked(backup) == []

    window.shutdown()
    assert clipboard.text() == ""
    services.shutdown()
    logger.remove(sink)
    assert services.paths.database.stat().st_size > 0
    assert leaked_files(services.paths.root, temporary) == {}
    logs = log_file.read_bytes() + log_file.with_name("app.log").read_bytes()
    assert logs.count(b"RuntimeError") >= 4  # as falhas provocadas foram registradas, só pelo tipo
    assert leaked(logs) == []
