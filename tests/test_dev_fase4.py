"""As cinco ferramentas da fase 4 usadas em seguida no app: nada do usuário sobra.

Cada dado é um texto inventado e único. No fim, eles são procurados nos arquivos do app, no log
detalhado, na área temporária e no backup já decifrado. A tela, a área de transferência e o
Explorer são simulados, e qualquer uso da rede falha.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import socket
import tempfile
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from loguru import logger
from PIL import Image

from featherbox.core.crypto import Cipher, derive_key
from featherbox.core.log import setup_logging
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.tools.captura_tela import logic as capture_logic
from featherbox.tools.captura_tela import screens
from featherbox.tools.conversor_dados import worker
from featherbox.tools.espaco_disco import explorer
from featherbox.tools.espaco_disco import logic as disk_logic
from featherbox.tools.leitor_jwt import logic as jwt_logic
from featherbox.tools.tokens_custo import logic as tokens_logic
from featherbox.tools.tokens_custo.prices import Price
from featherbox.ui.main_window import MainWindow

RECOVERY = "recuperacao-ficticia-do-backup"
MODEL = "ficticio/modelo-do-teste"  # preço salvo de propósito: prova que o backup foi lido
CLAIM = "pessoa-inventada-Qx71"
KEY = "segredo-inventado-do-token-com-tamanho-Rw82"


def _part(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _token() -> str:
    signed = ".".join(_part(json.dumps(part).encode()) for part in ({"alg": "HS256"}, {"s": CLAIM}))
    return f"{signed}.{_part(hmac.digest(KEY.encode(), signed.encode(), hashlib.sha256))}"


TOKEN = _token()
SECRETS = {
    "token": TOKEN,
    "assinatura do token": TOKEN.rpartition(".")[2],
    "conteúdo do token": CLAIM,
    "segredo do token": KEY,
    "texto contado": "parágrafo inventado Zt93",
    "valor convertido": "salário inventado Yp04",
    "nome de arquivo": "contrato-inventado-Lk15",
    "captura": "PIXELS-INVENTADOS-Hj26-PIXELS",
}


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
    """Dados por arquivo, no conteúdo ou no caminho. Imagem comprimida conta como vazamento."""
    found = {}
    for folder in folders:
        for path in folder.rglob("*"):
            content = path.read_bytes() if path.is_file() else b""
            names = leaked(str(path.relative_to(folder)).encode() + b"\n" + content)
            if content.startswith((b"\x89PNG", b"\xff\xd8", b"BM", b"RIFF")):
                names.append("captura")
            if names:
                found[str(path)] = names
    return found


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


class Session:
    """O app aberto, com o que o usuário faz em cada tela."""

    def __init__(self, window, services, loop, folder: Path) -> None:
        self.window, self.services = window, services
        self.loop, self.folder = loop, folder

    def settle(self) -> None:
        while tasks := self.services.running_tasks():
            _, late = self.loop.run_until_complete(asyncio.wait(tasks, timeout=60))
            assert not late, "um trabalho da tela não terminou em 60 s"
        self.loop.run_until_complete(asyncio.sleep(0))

    def jwt(self) -> None:
        page = self.window.open_tool("leitor_jwt")

        def fill() -> None:
            page.token.setPlainText(TOKEN)
            page.read()
            page.algorithm.setCurrentIndex(page.algorithm.findData("HS256"))
            page.secret.setText(KEY)
            page.check.click()

        fill()
        assert CLAIM in page.payload.toPlainText()
        assert page.result.text().startswith("Assinatura válida")
        for name in ("verify", "decode"):
            with pytest.MonkeyPatch.context() as patched:
                patched.setattr(jwt_logic, name, broken("token", "segredo do token"))
                fill()
            assert "válida" not in page.result.text()

    def tokens(self) -> None:
        page = self.window.open_tool("tokens_custo")
        page.text.setPlainText(SECRETS["texto contado"])
        page.count_now()
        self.settle()
        assert page.counts and all(count.tokens > 0 for count in page.counts.values())
        price = Price(
            MODEL, "Modelo do teste", "padrao", 0, Decimal(1), Decimal(2), None, None,
            "você", date(2026, 12, 24), "editado",
        )  # fmt: skip
        page._save_prices(page.prices.edited(price), "Preço salvo.")
        self.settle()
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(tokens_logic, "count_many", broken("texto contado"))
            page.count_now()
            self.settle()
        assert "RuntimeError" in page.status.text()

    def data(self) -> None:
        page = self.window.open_tool("conversor_dados")
        page.load(self.folder / "folha.json")
        page.convert()
        self.settle()
        assert SECRETS["valor convertido"] in page.result.text  # convertido, e não salvo
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(worker, "convert", broken("valor convertido"))
            page.convert()
            self.settle()
        assert "RuntimeError" in page.status.text()

    def disk(self, shown: list[str]) -> None:
        page = self.window.open_tool("espaco_disco")
        page.set_place(str(self.folder))
        page.analyze()
        self.settle()
        names = [Path(path).stem for _, path in page.files.entries]
        page.files.selectRow(names.index(SECRETS["nome de arquivo"]))
        page.reveal_button.click()
        self.settle()
        assert [Path(path).stem for path in shown] == [SECRETS["nome de arquivo"]]
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(disk_logic, "scan", broken("nome de arquivo"))
            page.analyze()
            self.settle()
        assert "RuntimeError" in page.status.text()

    def capture(self, qtbot) -> None:
        page = self.window.open_tool("captura_tela")
        copied = page.clipboard = FakeClipboard()
        page.start("monitor")
        qtbot.waitUntil(lambda: page.editor.image is not None, timeout=5000)
        assert SECRETS["captura"].encode() in page.editor.image.tobytes()
        page.editor.add(capture_logic.Redaction(capture_logic.Rect(0, 0, 5, 5)))
        page.copy()
        assert copied.image.width() == page.editor.image.width
        page.editor.undo()  # sem anotações, a tela não pergunta antes da próxima captura
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(screens, "grab_all", broken("captura"))
            page.start("monitor")
            qtbot.waitUntil(lambda: "Não foi possível" in page.status.text(), timeout=5000)
        assert self.window.isVisible()


class FakeClipboard:
    image = None

    def setImage(self, image) -> None:  # noqa: N802
        self.image = image


def broken(*secrets: str):
    """Função que falha com os dados do usuário na mensagem."""

    def fail(*args, **kwargs):
        raise RuntimeError(" ".join(SECRETS[secret] for secret in secrets))

    return fail


def opened_backup(services) -> bytes:
    manager = BackupManager(services)
    manager.set_password(RECOVERY, n=2**12)
    exported = manager.export()
    assert leaked(exported) == []
    with zipfile.ZipFile(io.BytesIO(exported)) as archive:
        manifest = archive.read("manifest.json")
        kdf = json.loads(manifest)["kdf"]
        key = derive_key(RECOVERY, base64.b64decode(kdf["salt"]), n=kdf["n"])
        return manifest + Cipher(key).decrypt_bytes(archive.read("dados.enc"))


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "usuario"
    folder.mkdir()
    value = json.dumps({"campo": SECRETS["valor convertido"]}, ensure_ascii=False)
    (folder / "folha.json").write_text(value, "utf-8")
    (folder / f"{SECRETS['nome de arquivo']}.txt").write_bytes(b"x" * 9000)
    return folder


def test_the_search_finds_what_it_should(tmp_path):
    """Sem isto, a varredura passaria mesmo que não achasse nada nunca."""
    for name, text in SECRETS.items():
        encoded = [text.encode("utf-8"), text.encode("utf-16"), json.dumps(text).encode()]
        encoded += [base64.b64encode(bytes(n) + text.encode() + b"fim") for n in range(3)]
        for content in encoded:
            assert name in leaked(b"antes" + content + b"depois"), name
    Image.new("RGB", (4, 4)).save(tmp_path / "sem-extensao", "PNG")
    assert list(leaked_files(tmp_path).values()) == [["captura"]]
    assert leaked(b"nada aqui") == []


def test_user_data_of_the_five_tools_does_not_stay_anywhere(
    qtbot, monkeypatch, tmp_path, make_services, loop, folder, log_file
):
    temporary = tmp_path / "temporarios"
    temporary.mkdir()
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temporary))  # vale também para os processos separados
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))

    def no_network(*args, **kwargs):
        raise AssertionError("o teste tentou usar a rede")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    shown: list[str] = []
    monkeypatch.setattr(explorer, "_select_in_explorer", shown.append)
    pattern = (SECRETS["captura"] + "." * (90 - len(SECRETS["captura"]))).encode()
    picture = Image.frombytes("RGB", (30, 20), pattern * 20)
    screen = capture_logic.Screen("Simulada", 0, 0, 30, 20, 1.0)
    monkeypatch.setattr(screens, "available", lambda: [screen])
    monkeypatch.setattr(screens, "describe", lambda _: screen)
    monkeypatch.setattr(screens, "grab_all", lambda target=None: [(screen, picture.copy())])

    services = make_services()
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

    session = Session(window, services, loop, folder)
    for use in (
        session.jwt,
        session.tokens,
        session.data,
        lambda: session.disk(shown),
        lambda: session.capture(qtbot),
    ):
        use()
        assert leaked_files(*app_folders) == {}  # com a tela ainda aberta
        assert services.trash.list_pending() == []

    backup = opened_backup(services)
    assert MODEL.encode() in backup  # o que foi salvo de propósito está lá
    assert leaked(backup) == []

    window.shutdown()
    services.shutdown()
    logger.remove(sink)
    assert services.paths.database.stat().st_size > 0
    assert leaked_files(services.paths.root, temporary) == {}
    logs = log_file.read_bytes() + log_file.with_name("app.log").read_bytes()
    assert logs.count(b"RuntimeError") >= 4  # as falhas provocadas foram registradas, só pelo tipo
    assert leaked(logs) == []
