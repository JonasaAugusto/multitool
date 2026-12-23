"""Tela dentro do Featherbox, sem modelo e sem rede."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.qt import dialogs
from featherbox_kit.transcription import system

from .. import logic, ui


def fake_worker(queue, options):
    queue.put(("stage", "Transcrevendo…"))
    queue.put(("progress", 0.5))
    queue.put(("segment", (0.0, 1.0, "olá")))
    queue.put(
        (
            "done",
            {
                "segments": [(0.0, 1.0, "olá")],
                "language": "pt",
                "duration": 1.0,
                "device": options["device"],
            },
        )
    )


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def _finish(loop, task):
    loop.run_until_complete(asyncio.wait([task], timeout=60))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_without_model(qtbot, tool_context, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "vazio"))
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    assert "ainda não baixado" in page.model_status.text()
    page.apply_params({"idioma": "pt", "formato": "srt", "tarefa": "traduzir", "x": 1})
    assert page.language.currentData() == "pt"
    assert page.format.currentData() == "srt"
    assert not page.run_button.isEnabled()
    page.start()
    assert "Baixe o modelo" in page.status.text()


def test_page_transcribes_and_saves(qtbot, tool_context, tmp_path, monkeypatch, loop):
    monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
    monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)

    original = logic.transcribe
    monkeypatch.setattr(
        ui.logic, "transcribe", lambda *a, **k: original(*a, **{**k, "target": fake_worker})
    )
    source = tmp_path / "reunião.wav"
    source.write_bytes(b"x")
    page.set_source(source)
    page.start()
    _finish(loop, page.task or asyncio.all_tasks(loop).pop())
    assert "olá" in page.preview.toPlainText()
    assert ctx.app.trash.count_pending() == 1
    page.format.setCurrentIndex(page.format.findData("srt"))
    assert ctx.app.trash.count_pending() == 1  # o formato anterior foi substituído
    assert page.save_button.artifact.name == "reunião.srt"
    target = tmp_path / "saida" / "r.srt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert "-->" in target.read_text("utf-8")
    assert not ctx.app.hub.signals


def test_page_shows_worker_error(qtbot, tool_context, tmp_path, monkeypatch, loop):
    monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
    monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)

    def broken(*a, **k):
        raise logic.TranscriptionError("falhou de propósito")

    monkeypatch.setattr(ui.logic, "transcribe", broken)
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")
    page.set_source(source)
    page.start()
    _finish(loop, page.task)
    assert "de propósito" in page.status.text()
    assert page.run_button.isEnabled() and ctx.app.trash.count_pending() == 0


def test_gpu_libraries_only_install_after_confirmation(
    qtbot, tool_context, tmp_path, monkeypatch, loop
):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "vazio"))
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    page._show_environment(("ffmpeg", system.Gpu("GPU de teste", 8000, 7000), False, 10**12))
    assert not page.gpu_card.isHidden() and not page.install_gpu_button.isHidden()
    installed = []
    monkeypatch.setattr(ui.cuda, "install", lambda *a: installed.append(a))
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: False)
    page.install_gpu()
    assert page.download_task is None and not installed
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: "proprietário" in a[2])
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    page.install_gpu()
    _finish(loop, page.download_task)
    assert len(installed) == 1
    assert "instaladas" in page.gpu_message.text()
    for task in asyncio.all_tasks(loop):  # nova verificação do computador
        _finish(loop, task)


def test_opening_the_page_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.transcricao.ui; "
        "print([m for m in ('numpy','ctranslate2','tokenizers','httpx') if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[4],
    )
    assert result.stdout.strip() == "[]", result.stderr
