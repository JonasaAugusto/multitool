"""Cartão de modelo, com download de mentira: nenhum teste usa rede ou modelo real."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from featherbox_kit.download import DownloadCancelled, ModelError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.model_card import ModelCard, ModelOffer

MB = 1024 * 1024
OFFER = ModelOffer("Modelo de fundo", 176 * MB, "Apache-2.0", "huggingface.co/<b>autor</b>/fundo")


class FakeContext:
    """Guarda a tarefa; finish() a executa, como faria o laço de eventos."""

    def __init__(self):
        self.pending = []

    def run_async(self, coroutine, on_done=None, on_error=None):
        assert on_error is not None
        self.pending.append((coroutine, on_done, on_error))

    def finish(self):
        coroutine, on_done, on_error = self.pending.pop()
        try:
            result = asyncio.run(coroutine)
        except Exception as error:
            on_error(error)
        else:
            on_done(result)


class FakeModel:
    """Baixa 100 MB por vez e para se for cancelado ou se houver erro marcado."""

    def __init__(self):
        self.done = 0
        self.starts = []
        self.error = None
        self.stop_after = None

    def download(self, progress, cancel):
        self.starts.append(self.done)
        if self.error:
            raise self.error
        while self.done < OFFER.size:
            if cancel.is_set():
                raise DownloadCancelled("Download interrompido.")
            self.done = progress.done = min(OFFER.size, self.done + 100 * MB)
            if self.stop_after:
                self.stop_after()

    def remove(self):
        self.done = 0


@pytest.fixture
def scene(qtbot):
    ctx, fake = FakeContext(), FakeModel()
    card = ModelCard(
        ctx,
        OFFER,
        is_ready=lambda: fake.done == OFFER.size,
        partial_bytes=lambda: fake.done,
        download=fake.download,
        remove=fake.remove,
    )
    qtbot.addWidget(card)
    changes = []
    card.ready_changed.connect(changes.append)
    yield SimpleNamespace(ctx=ctx, model=fake, card=card, changes=changes)
    for coroutine, *_ in ctx.pending:
        coroutine.close()


def test_nothing_is_downloaded_without_click(scene):
    card = scene.card
    card.refresh()
    assert not scene.ctx.pending and not scene.model.starts and not card.ready
    assert card.download_button.text() == "Baixar modelo (176 MB)"
    assert OFFER.license in card.details.text() and OFFER.origin in card.details.text()
    assert "não baixado" in card.status.text()
    for label in card.findChildren(QLabel):
        assert label.textFormat() == Qt.TextFormat.PlainText
        assert not label.openExternalLinks()
    for item in (card.download_button, card.stop_button, card.remove_button, card.bar):
        assert OFFER.title in item.accessibleName()
    assert card.stop_button.isHidden() and card.remove_button.isHidden()


def test_download_completes_and_signals_once(scene):
    card = scene.card
    card.download_button.click()
    assert card.download_button.isHidden() and not card.stop_button.isHidden()
    scene.ctx.finish()
    card.refresh()
    assert card.ready and scene.changes == [True]
    assert card.download_button.isHidden() and not card.remove_button.isHidden()
    assert card.bar.isHidden() and "verificado" in card.message.text()


def test_double_click_starts_one_download(scene):
    scene.card.download_button.click()
    scene.card.start()
    assert len(scene.ctx.pending) == 1


def test_interrupted_download_resumes(scene):
    card, fake = scene.card, scene.model
    fake.stop_after = lambda: card._cancel.set()  # a tela só pode ser tocada na thread dela
    card.download_button.click()
    scene.ctx.finish()
    assert "Download incompleto: 100 MB de 176 MB" in card.status.text()
    assert "mantida" in card.message.text() and scene.changes == []
    assert not card.download_button.isHidden()
    fake.stop_after = None
    card.download_button.click()
    assert card.stop_button.isEnabled()
    scene.ctx.finish()
    assert fake.starts == [0, 100 * MB] and card.ready


def test_stop_button_cancels(scene):
    card = scene.card
    card.download_button.click()
    card.stop_button.click()
    assert card._cancel.is_set() and not card.stop_button.isEnabled()
    scene.ctx.finish()
    assert scene.model.done == 0 and "interrompido" in card.message.text()
    assert not card.download_button.isHidden()


def test_progress_is_shown(scene):
    card = scene.card
    card.start()
    card._progress.done, card._progress.stage = 88 * MB, "Baixando fundo.onnx…"
    card._tick()
    assert card.bar.value() == 500
    assert card.message.text() == "Baixando fundo.onnx… 88 MB de 176 MB"


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (ModelError("O servidor respondeu HTTP 503."), "O servidor respondeu HTTP 503."),
        (RuntimeError("C:/pasta/secreta"), "Não foi possível baixar o modelo."),
    ],
)
def test_error_frees_the_button(scene, error, shown, caplog):
    scene.model.error = error
    scene.card.download_button.click()
    scene.ctx.finish()
    assert shown in scene.card.message.text()
    assert not scene.card.download_button.isHidden() and scene.card.download_button.isEnabled()
    assert "secreta" not in scene.card.message.text() + caplog.text


def test_remove_asks_first(scene, monkeypatch):
    card, fake = scene.card, scene.model
    fake.done = OFFER.size
    card.refresh()
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)
    card.remove_button.click()
    assert card.ready and fake.done
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    card.remove_button.click()
    assert not card.ready and scene.changes == [True, False]


@pytest.mark.parametrize("shared", [False, True])
def test_remove_of_shared_model_warns_about_other_tools(scene, monkeypatch, shared):
    card = scene.card
    card.offer = replace(OFFER, shared=shared)
    scene.model.done = OFFER.size
    card.refresh()
    asked = []
    monkeypatch.setattr(dialogs, "confirm", lambda _parent, *texts, **k: asked.append(texts))
    card.remove_button.click()
    assert len(asked) == 1 and scene.model.done
    assert ("todas as ferramentas" in asked[0][1]) is shared


def test_remove_failure_is_shown(scene, monkeypatch):
    def locked():
        raise PermissionError("em uso")

    scene.model.done = OFFER.size
    scene.card._remove = locked
    scene.card.refresh()
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    scene.card.remove_button.click()
    assert "Não foi possível apagar" in scene.card.message.text() and scene.card.ready


def test_without_remove_there_is_no_button(qtbot):
    card = ModelCard(
        FakeContext(),
        OFFER,
        is_ready=lambda: True,
        partial_bytes=lambda: OFFER.size,
        download=lambda progress, cancel: None,
    )
    qtbot.addWidget(card)
    assert card.ready and card.remove_button.isHidden()


def test_shutdown_cancels(scene):
    scene.card.start()
    cancel = scene.card._cancel
    assert isinstance(cancel, threading.Event) and not cancel.is_set()
    scene.card.shutdown()
    assert cancel.is_set() and not scene.card._timer.isActive()
    scene.ctx.finish()
    assert scene.model.done == 0
    scene.card.start()
    assert not scene.ctx.pending
