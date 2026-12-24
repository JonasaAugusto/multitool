"""Tela dentro do app, com vídeo e legenda gerados na hora; sem o ffmpeg, são pulados."""

import asyncio
import logging
import subprocess
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from featherbox_kit import media

from .. import logic, ui

try:
    TOOLS = logic.check_support()
except logic.BurnError:
    TOOLS = None
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")

SRT = (
    "1\n00:00:01,000 --> 00:00:02,000\nPrimeira ação\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSegunda fala, bem mais comprida\n"
)
ASS = (
    "[Script Info]\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
    "Style: Default,Arial,40,&H00FFFFFF,8\n\n[Events]\n"
    "Format: Start, End, Text\nDialogue: 0:00:01.00,0:00:02.00,Ação\n"
)


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    path = tmp_path_factory.mktemp("video") / "aula.mp4"
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y"]
    command += ["-f", "lavfi", "-i", "color=c=gray:s=640x360:r=10:d=5"]
    command += ["-f", "lavfi", "-i", "sine=d=5", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True)
    return path


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "pasta d'água, [x] ção"
    path.mkdir()
    return path


@pytest.fixture
def files(folder, source):
    """Vídeo e legenda de mesmo nome, numa pasta de nome difícil."""
    video, text = folder / "aula, d'água [1] ção.mp4", folder / "aula, d'água [1] ção.srt"
    video.write_bytes(source.read_bytes())
    text.write_text(SRT, "utf-8")
    return video, text


@pytest.fixture
def context(tool_context):
    return tool_context("queimar_legenda")


@pytest.fixture
def page(qtbot, context):
    page = ui.BurnPage(context)
    qtbot.addWidget(page)
    page.resize(900, 1100)
    yield page
    page.shutdown()


async def until(condition, limit=30.0):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "não terminou"
        QApplication.processEvents()
        await asyncio.sleep(0.01)


def write(path, content, encoding="utf-8"):
    path.write_bytes(content.encode(encoding))
    return path


# -- arquivos --
def test_video_and_subtitle_together(page, tmp_path):
    video = write(tmp_path / "a.mp4", "")
    text = write(tmp_path / "b.srt", SRT, "cp1252")

    async def scenario():
        page.open_files([text, video])
        await until(lambda: page.subtitle)

    asyncio.run(scenario())
    assert page.video == video and "a.mp4" in page.video_label.text()
    label = page.subtitle_label.text()
    assert "b.srt" in label and "SRT, 2 falas, texto em Windows-1252" in label


def test_subtitle_with_the_same_name_is_only_suggested(page, tmp_path):
    video, text = write(tmp_path / "a & b.mp4", ""), write(tmp_path / "a & b.srt", SRT)

    async def scenario():
        page.open_files([video])
        await until(lambda: not page.suggest.isHidden())
        assert page.suggest.text() == "Usar a && b.srt" and page.subtitle is None
        page.suggest.click()
        await until(lambda: page.subtitle)

    asyncio.run(scenario())
    assert page.subtitle_path == text and page.suggest.isHidden()


def test_old_and_cancelled_readings_are_thrown_away(page, monkeypatch, tmp_path):
    gate, real = threading.Event(), logic.read_subtitle
    old, new = write(tmp_path / "velha.srt", SRT), write(tmp_path / "nova.vtt", "WEBVTT\n\n" + SRT)
    finished = []

    def slow(path):
        if path == old:
            gate.wait(5)
        finished.append(path)
        return real(path)

    monkeypatch.setattr(logic, "read_subtitle", slow)

    async def scenario():
        page.open_files([old])
        assert "Lendo" in page.read_status.text() and not page.stop_reading.isHidden()
        page.open_files([new])
        await until(lambda: page.subtitle)
        page.open_files([old])
        page.stop_reading.click()
        gate.set()
        await until(lambda: finished.count(old) == 2)
        await asyncio.sleep(0.05)
        assert page.subtitle is None and page.read_status.text() == "Leitura cancelada."

    asyncio.run(scenario())


def test_bad_subtitle_and_unexpected_error(page, monkeypatch, tmp_path, caplog):
    async def scenario():
        page.open_files([write(tmp_path / "a.srt", "nada")])
        await until(lambda: "nenhuma fala" in page.read_status.text())

        def broken(path):
            raise RuntimeError(str(path))

        monkeypatch.setattr(logic, "read_subtitle", broken)
        page.open_files([tmp_path / "segredo.srt"])
        await until(lambda: "Erro inesperado" in page.read_status.text())

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert "RuntimeError" in caplog.text and "segredo" not in caplog.text


def test_missing_libass_is_explained(page, monkeypatch):
    monkeypatch.setattr(media, "find_tools", lambda: media.Tools("ffmpeg", "ffprobe"))
    monkeypatch.setattr(media, "has_filter", lambda *_: False)

    async def scenario():
        page.show()
        await until(lambda: not page.retry.isHidden())
        assert "libass" in page.support.text() and media.INSTALL_FFMPEG in page.support.text()
        monkeypatch.setattr(media, "has_filter", lambda *_: True)
        page.retry.click()
        await until(lambda: page.tools)
        assert page.support.isHidden() and page.retry.isHidden()

    asyncio.run(scenario())
