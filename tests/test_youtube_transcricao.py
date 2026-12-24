"""Do link do YouTube ao texto, pelas duas telas reais, dentro da janela do app.

O yt-dlp é o real, desviado para um servidor deste computador; o Whisper é um processo falso, com
arquivos de modelo de mentira. Qualquer conexão para fora deste computador faz o teste falhar.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import multiprocessing
import socket
import subprocess
import time
from pathlib import Path

import pytest
from loguru import logger
from PySide6.QtWidgets import QApplication

from featherbox.core.log import setup_logging
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.tools.transcricao import ui as receiver_ui
from featherbox.tools.youtube import logic as youtube
from featherbox.tools.youtube.tests.test_logic import URL, local_video_fixture  # noqa: F401
from featherbox.ui.main_window import MainWindow
from featherbox_kit.download import ModelFile
from featherbox_kit.qt import dialogs
from featherbox_kit.transcription import audio, model

ROOT = Path(__file__).parents[1]
MARK = "marcador-inventado-Kp52"
WEIGHTS = b"pesos de mentira"


def fake_whisper(queue, options):
    """No lugar do Whisper: lê o arquivo recebido e espera, se houver uma trava."""
    size = Path(options["source"]).stat().st_size
    queue.put(("stage", "Transcrevendo…"))
    while (Path(options["model"]) / "espere").exists():
        time.sleep(0.02)
    segments = [(0.0, 1.0, f"fala de {size} bytes")]
    done = {"segments": segments, "language": "pt", "duration": 1.0, "device": options["device"]}
    queue.put(("done", done))


class App:
    """A janela com as duas telas; ``video`` é o servidor local, com os pedidos que recebeu."""

    def __init__(self, window, services, loop, video, folder) -> None:
        self.window, self.services, self.loop = window, services, loop
        self.video, self.folder = video, folder
        self.model_downloads = []
        self.model_dir = services.paths.models / "transcricao" / model.FOLDER
        self.youtube = window.open_tool("youtube")
        self.youtube.folder = folder  # nunca a pasta Downloads real

    def install_model(self) -> None:
        self.model_dir.mkdir(parents=True, exist_ok=True)
        (self.model_dir / "model.bin").write_bytes(WEIGHTS)

    @property
    def shown(self) -> str:
        current = self.window.stack.currentWidget()
        return next(key for key, area in self.window.pages.items() if area is current)

    @property
    def receiver(self):
        return self.window.pages["tool:transcricao"].widget()

    def wait(self, done) -> None:
        async def turn():
            limit = time.monotonic() + 60
            while not done():
                assert time.monotonic() < limit, "a tela não terminou em 60 s"
                QApplication.processEvents()
                await asyncio.sleep(0.01)

        self.loop.run_until_complete(turn())

    def settle(self) -> None:
        self.wait(lambda: not self.services.running_tasks())
        self.loop.run_until_complete(asyncio.sleep(0))
        QApplication.processEvents()

    def click(self, button) -> None:
        assert button.isVisible() and button.isEnabled(), button.text()
        button.click()

    def send_sound(self) -> None:
        self.window.open_tool("youtube")
        self.youtube.url.setText(URL)
        self.click(self.youtube.sound_button)
        self.settle()

    def transcribe(self) -> str:
        self.click(self.receiver.run_button)
        self.settle()
        return self.receiver.preview.toPlainText()


@pytest.fixture
def app(qtbot, monkeypatch, make_services, loop, local_video, log_file, tmp_path):
    connect, resolve = socket.socket.connect, socket.getaddrinfo

    def only_local(sock, address):
        assert address[0] in ("127.0.0.1", "::1"), "o teste tentou sair deste computador"
        return connect(sock, address)

    def only_local_name(host, *args, **kwargs):
        assert host in ("127.0.0.1", "::1", "localhost"), "o teste tentou usar a rede"
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", only_local)
    monkeypatch.setattr(socket, "getaddrinfo", only_local_name)
    for name in ("LOCALAPPDATA", "APPDATA", "HF_HUB_CACHE"):
        monkeypatch.setenv(name, str(tmp_path / name))
    weights = ModelFile("model.bin", len(WEIGHTS), hashlib.sha256(WEIGHTS).hexdigest())
    monkeypatch.setattr(model, "FILES", (weights,))
    monkeypatch.setattr(receiver_ui.system, "detect_gpu", lambda: None)
    original = receiver_ui.logic.transcribe
    monkeypatch.setattr(
        receiver_ui.logic, "transcribe", lambda *a, **k: original(*a, **k, target=fake_whisper)
    )
    # O título que o yt-dlp informa é o nome do arquivo servido.
    local_video.name = f"{MARK}.mp4"
    (local_video.folder / "clipe.mp4").rename(local_video.folder / local_video.name)

    services = make_services()
    setup_logging(services.paths.logs, console=False)
    for name in ("featherbox_kit", "featherbox.tools"):
        logging.getLogger(name).setLevel(logging.DEBUG)  # o app só pede INFO
    sink = logger.add(log_file.with_name("app.log"), level=0, encoding="utf-8", diagnose=True)
    services.settings.update(login_enabled=False)
    window = MainWindow(services, AutoBackup(BackupManager(services)))
    window.allow_close = True
    qtbot.addWidget(window)
    window.show()
    folder = tmp_path / "salvos"
    folder.mkdir()
    state = App(window, services, loop, local_video, folder)
    monkeypatch.setattr(model, "download", lambda *a, **k: state.model_downloads.append(a))
    state.install_model()
    yield state
    window.shutdown()
    state.settle()
    logger.remove(sink)


def test_from_the_link_to_the_text(app):
    app.send_sound()
    page, served = app.receiver, app.video.folder / app.video.name
    assert app.shown == "tool:transcricao" and page.file_label.text() == f"{MARK}.mp4"
    assert page.source.read_bytes() == served.read_bytes()
    # Só preencheu: nenhum trabalho começou.
    assert page.task is None and not page.preview.toPlainText() and page.result is None
    assert not multiprocessing.active_children()

    assert f"fala de {served.stat().st_size} bytes" in app.transcribe()
    assert page.save_button.artifact.name == f"{MARK}.txt"
    assert app.model_downloads == [] and not list(app.folder.iterdir())


def test_a_file_already_downloaded_is_not_downloaded_again(app):
    app.youtube.url.setText(URL)
    app.youtube.audio.setChecked(True)
    app.click(app.youtube.run_button)
    app.settle()
    (saved,) = app.folder.iterdir()
    content, requests = saved.read_bytes(), len(app.video.requests)
    assert saved.name == f"{MARK}.mp3" and requests

    app.click(app.youtube.send_button)
    assert app.shown == "tool:transcricao" and app.receiver.source == saved
    assert app.receiver.task is None
    assert f"fala de {len(content)} bytes" in app.transcribe()
    assert len(app.video.requests) == requests and app.model_downloads == []
    assert saved.read_bytes() == content


def test_busy_receiver_refuses_and_the_sound_waits(app, monkeypatch):
    app.send_sound()
    first, hold = app.receiver.source, app.model_dir / "espere"
    hold.touch()
    app.click(app.receiver.run_button)
    app.wait(lambda: multiprocessing.active_children())
    running = app.receiver.task

    app.window.open_tool("youtube")
    app.click(app.youtube.sound_button)
    app.wait(lambda: app.youtube.task is None)
    requests = len(app.video.requests)
    assert app.shown == "tool:youtube" and "em andamento" in app.youtube.status.text()
    assert app.receiver.source == first and app.receiver.task is running and first.is_file()

    hold.unlink()
    app.settle()
    assert "fala de" in app.receiver.preview.toPlainText()
    app.click(app.youtube.send_button)  # o texto pronto ainda não foi salvo
    assert app.shown == "tool:youtube" and "não salva" in app.youtube.status.text()

    app.window.open_tool("transcricao")
    monkeypatch.setattr(dialogs, "confirm", lambda *args: True)
    app.click(app.receiver.discard_button)
    app.window.open_tool("youtube")
    app.click(app.youtube.send_button)
    assert app.shown == "tool:transcricao" and app.receiver.source != first
    assert not first.exists()  # o anterior só sai depois que o seguinte é aceito
    assert "fala de" in app.transcribe()
    assert len(app.video.requests) == requests and app.model_downloads == []


def test_without_the_model_the_file_waits_for_it(app):
    (app.model_dir / "model.bin").unlink()
    app.send_sound()
    page = app.receiver
    assert app.shown == "tool:transcricao" and page.source.is_file()
    assert "baixe antes o modelo" in page.status.text() and not page.run_button.isEnabled()
    assert app.model_downloads == []  # o download também só começa por clique
    app.install_model()
    page.on_show()
    assert "fala de" in app.transcribe() and app.model_downloads == []


def test_closing_leaves_no_process(app):
    app.send_sound()
    (app.model_dir / "espere").touch()
    app.click(app.receiver.run_button)
    app.wait(lambda: multiprocessing.active_children())
    app.window.shutdown()
    app.settle()
    assert not multiprocessing.active_children() and not app.services.running_tasks()


def test_the_title_and_the_link_stay_out_of_the_log_and_the_database(app, log_file, capfd):
    app.send_sound()
    app.transcribe()
    app.send_sound()  # recusado: há um texto não salvo
    assert "não salva" in app.youtube.status.text()
    (app.video.folder / app.video.name).unlink()
    app.click(app.youtube.sound_button)  # o download falha
    app.settle()
    assert "Nada baixado" in app.youtube.result_label.text()
    assert any(MARK in item.name for item in app.services.trash.list_pending())

    logger.debug("fim do roteiro")
    app.window.shutdown()
    app.settle()
    app.services.shutdown()
    root = app.services.paths.root
    logs = [log_file, log_file.with_name("app.log"), *app.services.paths.logs.iterdir()]
    database = [path for path in root.glob("featherbox.duckdb*") if path.is_file()]
    assert len(logs) > 2 and database and "fim do roteiro" in logs[1].read_text("utf-8")
    for path in logs + database:
        content = path.read_bytes()
        for secret in (MARK, URL, youtube.parse_url(URL).rsplit("=", 1)[1]):
            assert secret.encode() not in content, path.name
    assert MARK not in "".join(capfd.readouterr())


def test_every_delivered_extension_is_accepted():
    assert {*youtube.SOUND_EXTENSIONS, "mp3", "mp4"} <= set(audio.EXTENSIONS)


def test_the_original_youtube_work_is_in_the_history():
    def git(*arguments):
        return subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, text=True)

    try:
        top = git("rev-parse", "--show-toplevel")
    except OSError:
        pytest.skip("git não instalado")
    if top.returncode or Path(top.stdout.strip()).resolve() != ROOT.resolve():
        pytest.skip("fora de um repositório git")
    if git("rev-parse", "--is-shallow-repository").stdout.strip() == "true":
        pytest.skip("cópia sem o histórico completo")
    assert git("merge-base", "--is-ancestor", "92efbb8", "HEAD").returncode == 0
