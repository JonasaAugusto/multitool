"""Tela dentro do Featherbox, sem modelo e sem rede."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.handoff import FileOffer, HandoffError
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


@pytest.fixture
def ready_page(qtbot, tool_context, tmp_path, monkeypatch):
    """Tela com modelo e ffmpeg de mentira e o processo de transcrição falso."""
    monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
    monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    original = logic.transcribe
    monkeypatch.setattr(
        ui.logic, "transcribe", lambda *a, **k: original(*a, **{**k, "target": fake_worker})
    )
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    return page


def offer(folder, name="Título do vídeo.m4a", file="saida.m4a"):
    path = folder / file
    path.write_bytes(b"x")
    return FileOffer("audio", path, name)


def test_the_manifest_accepts_audio(services):
    assert services.registry.get("transcricao").accepts == ("audio",)


def test_received_file_waits_for_the_click(ready_page, tmp_path, loop):
    page, received = ready_page, offer(tmp_path)
    page.receive_file(received)
    assert page.source == received.path and page.file_label.text() == "Título do vídeo.m4a"
    assert page.task is None and page.download_task is None and not asyncio.all_tasks(loop)
    assert page.run_button.isEnabled() and "Clique em Transcrever" in page.status.text()
    page.start()
    _finish(loop, page.task)
    assert page.save_button.artifact.name == "Título do vídeo.txt"
    assert received.path.read_bytes() == b"x"  # quem recebe só lê
    page.set_source(tmp_path / "outro.wav")  # escolher à mão volta a usar o nome do arquivo
    assert page.file_label.text() == "outro.wav"


def test_running_transcription_refuses_a_file(ready_page, tmp_path, loop):
    page, first = ready_page, offer(tmp_path)
    page.receive_file(first)
    page.start()
    task = page.task
    with pytest.raises(HandoffError, match="em andamento"):
        page.receive_file(offer(tmp_path, "outro.m4a", "outro.m4a"))
    assert page.source == first.path and page.task is task and not page._cancel.is_set()
    _finish(loop, task)
    assert page.save_button.artifact.name == "Título do vídeo.txt"


def _transcribe(page, loop, received):
    page.receive_file(received)
    page.start()
    _finish(loop, page.task)


def test_unsaved_result_refuses_until_saved(ready_page, tmp_path, monkeypatch, loop):
    page = ready_page
    assert page.discard_button.isHidden()
    _transcribe(page, loop, offer(tmp_path))
    second = offer(tmp_path, "outro.m4a", "outro.m4a")
    with pytest.raises(HandoffError, match="não salva"):
        page.receive_file(second)
    assert "olá" in page.preview.toPlainText() and page.ctx.app.trash.count_pending() == 1
    assert page.file_label.text() == "Título do vídeo.m4a" and not page.discard_button.isHidden()
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(tmp_path / "salvo.txt"))
    page.save_button.save()
    assert page.discard_button.isHidden()
    page.receive_file(second)
    assert page.source == second.path and (tmp_path / "salvo.txt").is_file()


def test_unsaved_result_can_be_discarded(ready_page, tmp_path, monkeypatch, loop):
    page = ready_page
    _transcribe(page, loop, offer(tmp_path))
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: False)
    page.discard_result()
    assert page.ctx.app.trash.count_pending() == 1
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: True)
    page.discard_result()
    assert page.ctx.app.trash.count_pending() == 0 and not page.preview.toPlainText()
    assert page.discard_button.isHidden() and not page.save_button.isEnabled()
    page.format.setCurrentIndex(page.format.findData("srt"))  # não traz o texto de volta
    assert page.ctx.app.trash.count_pending() == 0
    page.receive_file(offer(tmp_path))


def test_result_removed_in_the_trash_does_not_block(ready_page, tmp_path, loop):
    page = ready_page
    _transcribe(page, loop, offer(tmp_path))
    page.ctx.app.trash.empty()
    page.receive_file(offer(tmp_path, "outro.m4a"))
    assert page.file_label.text() == "outro.m4a"


def test_unsupported_or_missing_file(ready_page, tmp_path):
    page = ready_page
    with pytest.raises(HandoffError, match="formato"):
        page.receive_file(offer(tmp_path, "Título.m4a", "saida.exe"))
    assert page.source is None
    received = offer(tmp_path)
    page.receive_file(received)
    received.path.unlink()
    page.start()
    assert page.task is None and "não existe mais" in page.status.text()


def test_received_file_without_model(qtbot, tool_context, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "vazio"))
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    page.receive_file(offer(tmp_path))
    assert page.source and not page.run_button.isEnabled() and page.download_task is None
    assert "ainda não baixado" in page.model_status.text() and "modelo" in page.status.text()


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
