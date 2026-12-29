"""Cartão e opções de linha de comando do complemento da placa de vídeo. Nada é baixado."""

from __future__ import annotations

import argparse
from types import SimpleNamespace

import pytest

from featherbox_kit import cli_gpu, gpu
from featherbox_kit.download import ModelError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.gpu_card import GpuCard


@pytest.fixture
def disk(monkeypatch, tmp_path):
    """O complemento de mentira: instalado ou não, e o que foi pedido."""
    state = SimpleNamespace(installed=False, calls=[], error=None, where=tmp_path / "placa")

    def install(models_dir, progress, cancel):
        state.calls.append(models_dir)
        if state.error:
            raise state.error
        state.installed = True

    def remove(_models_dir):
        state.installed = False

    monkeypatch.setattr(gpu, "unsupported", lambda: "")
    monkeypatch.setattr(gpu, "locate", lambda _dir: state.where if state.installed else None)
    monkeypatch.setattr(gpu, "bytes_on_disk", lambda _dir: 9 if state.installed else 0)
    monkeypatch.setattr(gpu, "install", install)
    monkeypatch.setattr(gpu, "remove", remove)
    return state


class Context:
    def __init__(self, folder):
        self.models_dir, self.pending = folder, []

    def run_async(self, coroutine, done, failed):
        self.pending.append((coroutine, done, failed))

    async def finish(self):
        coroutine, done, failed = self.pending.pop()
        try:
            value = await coroutine
        except Exception as error:
            failed(error)
        else:
            done(value)


@pytest.fixture
def card(qtbot, disk, tmp_path):
    ctx = Context(tmp_path)
    made = GpuCard(ctx, "Fica mais rápido.")
    qtbot.addWidget(made)
    yield made
    for coroutine, *_ in ctx.pending:
        coroutine.close()


def answer(monkeypatch, accepted):
    asked = []

    def confirm(_parent, *texts):
        asked.append(texts)
        return accepted

    monkeypatch.setattr(dialogs, "confirm", confirm)
    return asked


def test_nothing_starts_without_accepting_the_notice(card, disk, monkeypatch):
    asked = answer(monkeypatch, False)
    assert card.box.isHidden() and card.chosen() is None
    assert "Microsoft" in card.details.text() and "Fica mais rápido." in card.details.text()
    card.download_button.click()
    assert asked[0][1] == gpu.NOTICE and not card.ctx.pending and not disk.calls


def test_installs_uses_and_removes(card, disk, monkeypatch):
    import asyncio

    answer(monkeypatch, True)
    card.download_button.click()
    asyncio.run(card.ctx.finish())
    assert disk.calls and card.ready and not card.box.isHidden()
    assert "Complemento instalado" in card.message.text()
    assert card.chosen() == disk.where
    card.box.setChecked(False)
    assert card.chosen() is None
    card.allow(False)
    assert not card.box.isEnabled() and not card.remove_button.isEnabled()
    card.allow(True)
    card.remove_button.click()
    assert not card.ready and card.box.isHidden()


def test_card_that_failed_the_test_is_explained(card, disk, monkeypatch):
    import asyncio

    answer(monkeypatch, True)
    disk.error = ModelError(gpu.NO_HARDWARE)
    card.start()
    asyncio.run(card.ctx.finish())
    assert card.message.text() == gpu.NO_HARDWARE and card.chosen() is None
    assert not card.download_button.isHidden()


def test_unsupported_computer_cannot_download(qtbot, disk, monkeypatch, tmp_path):
    monkeypatch.setattr(gpu, "unsupported", lambda: "Só no Windows.")
    asked = answer(monkeypatch, True)
    made = GpuCard(Context(tmp_path), "")
    qtbot.addWidget(made)
    made.start()
    assert made.problem.text() == "Só no Windows." and not made.problem.isHidden()
    assert not made.download_button.isEnabled() and not asked and not made.ctx.pending


# -- linha de comando ------------------------------------------------------------
def parse(*options):
    parser = argparse.ArgumentParser()
    cli_gpu.add_arguments(parser)
    return parser.parse_args(options)


def test_cli_uses_the_processor_by_default(disk, tmp_path, capsys):
    disk.installed = True
    assert cli_gpu.prepare(parse(), tmp_path) is None
    assert not disk.calls and not capsys.readouterr().err


def test_cli_warns_when_it_is_missing(disk, tmp_path, capsys):
    assert cli_gpu.prepare(parse("--placa-de-video"), tmp_path) is None
    assert gpu.NOT_INSTALLED in capsys.readouterr().err and not disk.calls


def test_cli_installs_only_when_asked_and_shows_the_notice(disk, tmp_path, capsys):
    options = parse("--placa-de-video", "--instalar-placa-de-video")
    assert cli_gpu.prepare(options, tmp_path) == disk.where
    assert gpu.NOTICE in capsys.readouterr().err and disk.calls == [tmp_path]
