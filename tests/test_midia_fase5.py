"""As quatro ferramentas da fase 5 usadas em seguida no app: original intacto e nada para trás.

Em cada uma há um uso completo, um cancelamento no meio e um erro inesperado. O ffmpeg é o de
verdade; os modelos são trocados por processos falsos. Nada toca, e qualquer uso da rede falha.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import multiprocessing
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from loguru import logger
from PIL import Image
from PySide6.QtWidgets import QApplication

from featherbox.core.log import setup_logging
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.tools.ampliar_imagem import logic as enlarge_logic
from featherbox.tools.ampliar_imagem import model as enlarge_model
from featherbox.tools.ampliar_imagem.tests import test_cli as enlarge_cli
from featherbox.tools.ampliar_imagem.tests import test_ui as enlarge_ui
from featherbox.tools.cortar_video import logic as cut_logic
from featherbox.tools.queimar_legenda import logic as burn_logic
from featherbox.tools.reduzir_ruido import logic as noise_logic
from featherbox.tools.reduzir_ruido import model as noise_model
from featherbox.tools.reduzir_ruido import player
from featherbox.tools.reduzir_ruido.tests import test_ui as noise_ui
from featherbox.ui.main_window import MainWindow
from featherbox_kit import media, programs
from featherbox_kit.qt import dialogs

try:
    TOOLS = burn_logic.check_support()
except burn_logic.BurnError:
    TOOLS = None

SECRETS = {
    "pasta": "pasta-inventada-Mx52",
    "arquivo": "gravacao-inventada-Nb27",
    "legenda": "fala inventada Kv38",
}
SRT = f"1\n00:00:01,000 --> 00:00:03,000\n{SECRETS['legenda']}\n"


def leaked(content: bytes) -> list[str]:
    """Quais dados aparecem. Eles não têm acento, então ficam iguais também em JSON."""
    return [
        name
        for name, text in SECRETS.items()
        if text.encode() in content or text.encode("utf-16-le") in content
    ]


def leaked_files(*folders: Path) -> dict[str, list[str]]:
    """Dados no conteúdo ou no caminho, e qualquer mídia ou pasta de trabalho esquecida."""
    found = {}
    for folder in folders:
        for path in folder.rglob("*"):
            names = leaked(str(path.relative_to(folder)).encode())
            if path.is_file():
                names += leaked(path.read_bytes())
            if path.name.startswith(".parcial-") or path.suffix in (".f32", ".wav", ".png", ".ass"):
                names.append("sobra")
            if names:
                found[str(path)] = names
    return found


def digests(folder: Path) -> dict[str, str]:
    files = (path for path in folder.iterdir() if path.is_file())
    return {path.name: hashlib.md5(path.read_bytes()).hexdigest() for path in files}


@pytest.fixture
def originals(tmp_path):
    folder = tmp_path / f"{SECRETS['pasta']} d'água [1]"
    folder.mkdir()
    name = SECRETS["arquivo"]
    make = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=8", "-f", "lavfi", "-i", "sine=d=8"]
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", *make, "-g", "20", "-pix_fmt", "yuv420p"]
    subprocess.run([*command, str(folder / f"{name}.mp4")], check=True)
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=d=3"]
    subprocess.run([*command, str(folder / f"{name}.wav")], check=True)
    (folder / f"{name}.srt").write_text(SRT, "utf-8")
    Image.new("RGB", (40, 30), "red").save(folder / f"{name}.png")
    return folder


@pytest.fixture
def opened(monkeypatch):
    """Todos os programas que o app abriu."""
    started, real = [], subprocess.Popen

    def popen(*args, **options):
        started.append(real(*args, **options))
        return started[-1]

    monkeypatch.setattr(programs.subprocess, "Popen", popen)
    return started


class Session:
    """O app aberto; cada método usa uma tela três vezes: completa, cancelada e com erro."""

    def __init__(self, window, services, loop, originals: Path, output: Path) -> None:
        self.window, self.services, self.loop = window, services, loop
        self.originals, self.output = originals, output

    def file(self, suffix: str) -> Path:
        return self.originals / f"{SECRETS['arquivo']}{suffix}"

    def until(self, condition, limit: float = 60.0) -> None:
        async def wait() -> None:
            end = time.monotonic() + limit
            while not condition():
                assert time.monotonic() < end, "não terminou"
                QApplication.processEvents()
                await asyncio.sleep(0.01)

        self.loop.run_until_complete(wait())

    def settle(self) -> None:
        self.until(lambda: not self.services.running_tasks())

    def save_as(self, patched, name: str) -> Path:
        target = self.output / name
        patched.setattr(dialogs, "ask_save_path", lambda *_args, **_options: str(target))
        return target

    def partial(self) -> bool:
        return any(self.output.glob(".parcial-*"))

    def fail(self, module, name: str, start, status) -> None:
        def broken(*_args, **_options):
            raise RuntimeError(" ".join(SECRETS.values()))

        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(module, name, broken)
            self.save_as(patched, "erro.mp4")
            start()
            self.settle()
        assert "Erro inesperado" in status.text() and not leaked(status.text().encode())

    def stop_ffmpeg(self, start, page) -> None:
        """Cancela com o ffmpeg gravando, em tempo real para dar tempo."""
        real = media.run
        with pytest.MonkeyPatch.context() as patched:
            self.save_as(patched, "cancelado.mp4")
            patched.setattr(media, "run", lambda tools, args, **o: real(tools, ["-re", *args], **o))
            start()
            self.until(self.partial)
            page.cancel_button.click()
            self.settle()
        assert "cancelad" in page.status.text()

    def cut(self) -> None:
        page = self.window.open_tool("cortar_video")
        page.open_file(self.file(".mp4"))
        self.until(lambda: page.source)
        page.start.setText("3")
        page.end.setText("6")
        self.until(lambda: page.cut_button.isEnabled())
        with pytest.MonkeyPatch.context() as patched:
            target = self.save_as(patched, "corte.mp4")
            page.cut_button.click()
            self.settle()
        assert 3 < media.probe(TOOLS, target).duration < 4.2  # do quadro-chave dos 2 s até os 6 s
        page.options["exato"].click()
        self.until(lambda: page.cut_button.isEnabled())
        self.stop_ffmpeg(page.cut_button.click, page)
        self.fail(cut_logic, "cut", page.cut_button.click, page.status)

    def burn(self) -> None:
        page = self.window.open_tool("queimar_legenda")
        page.open_files([self.file(".mp4"), self.file(".srt")])
        self.until(lambda: page.burn_button.isEnabled())
        with pytest.MonkeyPatch.context() as patched:
            target = self.save_as(patched, "legendado.mp4")
            page.burn_button.click()
            self.settle()
        assert media.probe(TOOLS, target).duration == pytest.approx(8, abs=0.2)
        self.stop_ffmpeg(page.burn_button.click, page)
        self.fail(burn_logic, "burn", page.burn_button.click, page.status)

    def enlarge(self) -> None:
        chosen = enlarge_model.MODELS["rapido"]
        self.fake_model(Path("ampliar_imagem", chosen.folder), chosen.file)
        page = self.window.open_tool("ampliar_imagem")
        page.open_image(self.file(".png"))
        self.until(lambda: page.run_button.isEnabled())
        real = enlarge_logic.enlarge
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(enlarge_logic, "available_memory", lambda: 8_000_000_000)
            fake = functools.partial(real, target=enlarge_cli.fake_process)
            patched.setattr(enlarge_logic, "enlarge", fake)
            target = self.save_as(patched, "ampliada.png")
            page.run_button.click()
            self.until(lambda: page.job is None and not page.compare.busy)
            page.save_button.click()
            self.settle()
            with Image.open(target, formats=("PNG",)) as image:
                assert image.size == (80, 60)
            stuck = functools.partial(real, target=enlarge_ui.stuck_process)
            patched.setattr(enlarge_logic, "enlarge", stuck)
            page.run_button.click()
            self.until(lambda: "25%" in page.status.text())
            page.cancel_button.click()
            self.settle()
            assert "Nada foi gerado" in page.status.text()
            self.fail(enlarge_logic, "enlarge", page.run_button.click, page.status)

    def noise(self) -> None:
        self.fake_model(Path("reduzir_ruido", noise_model.FOLDER), noise_model.FILE)
        page = self.window.open_tool("reduzir_ruido")
        page.open_file(self.file(".wav"))
        self.until(lambda: page.run_button.isEnabled())
        follow, real = page.whole_follow, noise_logic.clean
        with pytest.MonkeyPatch.context() as patched:
            half = functools.partial(real, target=noise_ui.half_process)
            patched.setattr(noise_logic, "clean", half)
            target = self.save_as(patched, "sem-ruido.wav")
            page.run_button.click()
            self.settle()
            page.save_button.click()
            self.settle()
            assert media.probe(TOOLS, target).duration == pytest.approx(3, abs=0.1)
            stuck = functools.partial(real, target=noise_ui.stuck_process)
            patched.setattr(noise_logic, "clean", stuck)
            page.open_file(self.file(".wav"))  # o que já foi tratado não é tratado de novo
            self.until(lambda: page.run_button.isEnabled())
            page.run_button.click()
            self.until(lambda: "25%" in follow.status.text())
            follow.cancel_button.click()
            self.settle()
            assert "Nada foi gravado" in follow.status.text()
        self.fail(noise_logic, "clean", page.run_button.click, follow.status)

    def fake_model(self, folder: Path, file) -> None:
        """Um arquivo do tamanho certo: quem o abriria é o processo falso."""
        path = self.services.paths.models / folder / file.name
        path.parent.mkdir(parents=True)
        with path.open("wb") as stream:
            stream.truncate(file.size)


def test_the_search_finds_what_it_should(tmp_path):
    """Sem isto, a varredura passaria mesmo que não achasse nada nunca."""
    for name, text in SECRETS.items():
        for content in (text.encode(), text.encode("utf-16"), json.dumps(text).encode()):
            assert leaked(b"antes" + content + b"depois") == [name]
    for name in (f"{SECRETS['arquivo']}.txt", ".parcial-1.mp4", "original.f32"):
        (tmp_path / name).touch()
    assert len(leaked_files(tmp_path)) == 3
    assert leaked(b"nada aqui") == []


@pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")
def test_originals_stay_the_same_and_nothing_is_left(
    qtbot, monkeypatch, tmp_path, make_services, loop, originals, opened, log_file
):
    temporary, output = tmp_path / "temporarios", tmp_path / "saidas"
    temporary.mkdir()
    output.mkdir()
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temporary))  # vale também para os processos separados
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    for name in ("getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, lambda *_args, **_options: pytest.fail("usou a rede"))
    monkeypatch.setattr(player, "play", lambda _path: pytest.fail("tocou som"))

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
    before = digests(originals)
    assert len(before) == 4

    session = Session(window, services, loop, originals, output)
    for use, saved in (
        (session.cut, "corte.mp4"),
        (session.burn, "legendado.mp4"),
        (session.enlarge, "ampliada.png"),
        (session.noise, "sem-ruido.wav"),
    ):
        use()
        assert digests(originals) == before and len(list(originals.iterdir())) == 4, saved
        assert [path.name for path in output.iterdir()] == [saved]  # sem parcial nem cancelado
        (output / saved).unlink()
        assert opened and all(process.poll() is not None for process in opened), saved
        assert multiprocessing.active_children() == [], saved
        assert services.trash.list_pending() == [], saved
        assert leaked_files(*app_folders) == {}, saved  # com a tela ainda aberta

    window.shutdown()
    services.shutdown()
    logger.remove(sink)
    assert services.paths.database.stat().st_size > 0
    assert leaked_files(services.paths.root, temporary) == {}
    logs = log_file.read_bytes() + log_file.with_name("app.log").read_bytes()
    assert logs.count(b"RuntimeError") >= 4  # as falhas provocadas foram registradas, só pelo tipo
    assert leaked(logs) == []
