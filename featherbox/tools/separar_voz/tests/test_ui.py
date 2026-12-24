"""Tela com o motor falso. Nada é baixado, tocado ou mostrado.

``CHOSEN`` é sempre trocado: a escolha do modelo não pode mudar nenhum destes casos.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QApplication, QLabel

from featherbox_kit import media
from featherbox_kit.qt.host import StandaloneContext

from .. import audio, catalog, logic, ui
from . import test_logic
from .test_logic import DATA, MODEL

PACKAGE = ui.__package__
song = test_logic.source  # fixture: um segundo de ruído em "Canção.wav"


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "CHOSEN", MODEL)
    monkeypatch.setattr(catalog, "download", lambda *_: pytest.fail("baixou sem pedido"))
    for name in ("LOCALAPPDATA", "XDG_DATA_HOME", "HF_HUB_CACHE"):
        monkeypatch.setenv(name, str(tmp_path / "dados"))
    (tmp_path / "temporaria").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temporaria"))


@pytest.fixture
def context(tmp_path, loop):
    context = StandaloneContext("separar_voz", models_dir=tmp_path / "modelos")
    yield context
    loop.run_until_complete(context.cancel_tasks())
    context.close()


@pytest.fixture
def make_page(qtbot, context):
    pages = []

    def make():
        page = ui.SeparationPage(context)
        qtbot.addWidget(page)
        pages.append(page)
        return page

    yield make
    for page in pages:
        page.shutdown()


@pytest.fixture
def ready(context):
    """O modelo de mentira já no lugar."""
    file = context.models_dir / MODEL.folder / MODEL.file.name
    file.parent.mkdir(parents=True)
    file.write_bytes(DATA)


@pytest.fixture
def info(monkeypatch):
    """Duração e faixas informadas, sem o ffmpeg. Troque ``streams`` e ``duration``."""
    values = {"duration": 180.0, "streams": (stream(2),)}

    def read_info(path, *, cancel=None):
        return media.Info(path, "wav", 0.0, values["duration"], 1, values["streams"])

    monkeypatch.setattr(audio, "read_info", read_info)
    return values


def stream(channels, language="", index=0):
    fields = {"width": 0, "height": 0, "rotation": 0, "pix_fmt": "", "hdr": False}
    return media.Stream(
        index=index,
        kind="audio",
        codec="pcm_s16le",
        start=0.0,
        attached_pic=False,
        channels=channels,
        sample_rate=44_100,
        language=language,
        **fields,
    )


def wait(loop, condition, limit=20.0):
    async def until():
        end = time.monotonic() + limit
        while not condition():
            assert time.monotonic() < end, "não terminou"
            QApplication.processEvents()
            await asyncio.sleep(0.005)

    loop.run_until_complete(until())


def choose(loop, page, path):
    page.open_file(path)
    wait(loop, lambda: page._reading is None)


def texts(widget):
    return [label.text() for label in widget.findChildren(QLabel)]


# -- modelo --------------------------------------------------------------------
def test_everything_about_the_model_comes_before_the_download_button(make_page):
    card = make_page().model_card
    text = "\n".join(texts(card))
    for part in (MODEL.license_note, MODEL.data_note, MODEL.quality_note, MODEL.repository):
        assert part in text
    notes = next(label for label in card.findChildren(QLabel) if MODEL.data_note in label.text())
    buttons = next(
        index
        for index in range(card.body.count())
        if (line := card.body.itemAt(index).layout()) and line.indexOf(card.download_button) >= 0
    )
    assert card.body.indexOf(notes) < buttons
    assert not card.download_button.isHidden()


def test_opening_and_choosing_neither_downloads_nor_separates(
    make_page, loop, info, song, monkeypatch, tmp_path
):
    monkeypatch.setattr(logic, "separate", lambda *_a, **_k: pytest.fail("separou sem pedido"))
    page = make_page()
    page.on_show()
    choose(loop, page, song)
    assert "Canção.wav" in page.file_label.text() and "00:03:00" in page.file_label.text()
    assert "Falta o modelo" in page.hint.text() and not page.test_button.isEnabled()
    assert page.quality.text() == logic.QUALITY_NOTE and not page.quality.isHidden()
    assert not list((tmp_path / "temporaria").iterdir())


def test_downloads_only_on_click(make_page, loop, info, song, context, monkeypatch):
    calls = []

    def download(model, folder, progress, cancel):
        calls.append(model)
        file = folder / model.folder / model.file.name
        file.parent.mkdir(parents=True)
        file.write_bytes(DATA)

    monkeypatch.setattr(catalog, "download", download)
    page = make_page()
    choose(loop, page, song)
    assert not calls
    page.model_card.download_button.click()
    wait(loop, lambda: page.model_card.ready)
    assert calls == [MODEL] and page.test_button.isEnabled()


def test_without_a_chosen_model_the_screen_explains(make_page, loop, info, song, monkeypatch):
    monkeypatch.setattr(catalog, "CHOSEN", None)
    page = make_page()
    page.on_show()
    assert logic.NOT_CHOSEN in texts(page) and page.model_card is None
    choose(loop, page, song)
    for control in (page.drop, page.test_button, page.whole_button):
        assert not control.isEnabled()


def test_opening_imports_nothing_heavy():
    code = (
        f"import sys, {PACKAGE}.ui\n"
        "print([m for m in ('numpy', 'onnxruntime', 'httpx') if m in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "[]", done.stderr


# -- arquivo -------------------------------------------------------------------
def test_offers_the_track_only_when_there_is_a_choice(make_page, loop, info, song, ready):
    page = make_page()
    choose(loop, page, song)
    assert page.track.isHidden() and page.start.maximumTime() == QTime(0, 2, 59)
    info["streams"] = (stream(2, "por"), stream(1, index=1))
    choose(loop, page, song)
    assert not page.track.isHidden() and not page.track_note.isHidden()
    assert [page.track.itemText(i) for i in range(2)] == [
        "Faixa 1, por, 2 canais",
        "Faixa 2, 1 canal",
    ]


def test_unreadable_file_is_explained(make_page, loop, song, ready, monkeypatch, caplog):
    def fail(error):
        def read_info(_path, *, cancel=None):
            raise error

        monkeypatch.setattr(audio, "read_info", read_info)

    page = make_page()
    fail(audio.AudioError("O arquivo não tem som."))
    choose(loop, page, song)
    assert page.file_status.text() == "O arquivo não tem som." and not page.test_button.isEnabled()
    fail(ValueError("segredo Canção.wav"))
    choose(loop, page, song)
    assert "Erro inesperado" in page.file_status.text()
    assert "ValueError" in caplog.text and "Canção" not in caplog.text


def test_a_second_file_replaces_the_one_being_read(make_page, loop, info, song, monkeypatch):
    read_info, cancelled = audio.read_info, []

    def slow(path, *, cancel):
        if path.name == "lenta.wav":
            cancelled.append(cancel.wait(10))
        return read_info(path)

    monkeypatch.setattr(audio, "read_info", slow)
    page = make_page()
    page.open_file(Path("lenta.wav"))
    choose(loop, page, song)
    wait(loop, lambda: cancelled)
    loop.run_until_complete(asyncio.sleep(0.05))
    assert cancelled == [True] and "Canção.wav" in page.file_label.text()
    assert page.info.path == song
