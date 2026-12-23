"""Backup restaurado com ferramentas abertas: quem usa os dados é avisado."""

from __future__ import annotations

import asyncio
import importlib
import threading

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QPlainTextEdit

from featherbox.core import context as core_context
from featherbox.services.backup import (
    AutoBackup,
    BackupError,
    BackupManager,
    WrongPasswordError,
)
from featherbox.ui import dialogs
from featherbox.ui.main_window import MainWindow
from featherbox_kit.events import Event
from featherbox_kit.qt.host import StandaloneContext

PASSWORD = "senha fictícia de teste"
N = 2**12


@pytest.fixture
def backup(make_services):
    """Backup de outro computador, com dados e configuração diferentes do padrão."""
    other = make_services("outro")
    other.tool_context("tone_checker").data.set("estilo", "Estilo do backup")
    other.settings.update(ping_interval_minutes=37)
    manager = BackupManager(other)
    manager.set_password(PASSWORD, n=N)
    return manager.export()


def test_restore_warns_once_with_everything_in_place(services, backup):
    ctx = services.tool_context("tone_checker")
    ctx.data.set("estilo", "Estilo antigo")
    seen = []
    ctx.data_restored.subscribe(
        lambda: seen.append((ctx.data.get("estilo"), ctx.settings.ping_interval_minutes))
    )
    BackupManager(services).restore(backup, PASSWORD)
    assert seen == [("Estilo do backup", 37)]


def test_refused_backup_warns_nobody(services, backup):
    seen = []
    services.tool_context("ping").data_restored.subscribe(lambda: seen.append(1))
    manager = BackupManager(services)
    with pytest.raises(WrongPasswordError):
        manager.restore(backup, "outra senha qualquer")
    with pytest.raises(BackupError):
        manager.restore(b"qualquer coisa", PASSWORD)
    assert seen == []


def test_broken_listener_does_not_stop_the_others(services, backup):
    seen = []

    def broken() -> None:
        raise RuntimeError("falhou")

    event = services.tool_context("ping").data_restored
    event.subscribe(broken)
    unsubscribe = event.subscribe(lambda: seen.append("tela"))
    event.subscribe(lambda: seen.append("serviço"))
    manager = BackupManager(services)
    assert manager.restore(backup, PASSWORD) == 1
    assert seen == ["tela", "serviço"]
    unsubscribe()
    manager.restore(backup, PASSWORD)
    assert seen == ["tela", "serviço", "serviço"]


def test_project_outside_the_app_can_warn_too(services):
    context = StandaloneContext("exemplo")
    assert type(context.data_restored) is type(services.tool_context("ping").data_restored) is Event
    seen = []
    unsubscribe = context.data_restored.subscribe(lambda: seen.append(context.data.get("nome")))
    context.data.set("nome", "novo")
    assert seen == []
    context.data_restored.emit()
    unsubscribe()
    context.data_restored.emit()
    assert seen == ["novo"]
    context.close()


def test_released_page_is_never_called_again(services, monkeypatch):
    monkeypatch.setattr(core_context, "_RELEASE_GRACE", 0.05)
    page, other = services.page_context("conversor"), services.tool_context("conversor")
    calls = []

    async def ok():
        return "pronto"

    async def fail():
        raise RuntimeError("falhou")

    async def main():
        page.set_signal("busy", "Convertendo")
        page.run_async(ok(), calls.append, calls.append)
        page.run_async(fail(), calls.append, calls.append)
        stuck = page.run_async(asyncio.sleep(60), calls.append, calls.append)
        other.run_async(ok(), lambda value: calls.append(f"outra: {value}"))
        page.release()
        assert services.hub.signals == {}
        await asyncio.wait([stuck], timeout=5)
        assert stuck.cancelled()

    asyncio.run(main())
    assert calls == ["outra: pronto"]


def test_released_page_keeps_the_signal_of_its_service(services):
    page = services.page_context("ping")
    assert page.service() is services.tool_context("ping").service()
    services.tool_context("ping").set_signal("error", "1 fora do ar")
    page.release()
    assert services.hub.signals["ping"].text == "1 fora do ar"


@pytest.fixture
def window(qtbot, services):
    result = MainWindow(services, AutoBackup(BackupManager(services)))
    result.allow_close = True
    qtbot.addWidget(result)
    yield result
    result.shutdown()


def _delete_dropped_pages() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _texts(page) -> list[str]:
    return [field.toPlainText() for field in page.findChildren(QPlainTextEdit)]


def test_restoring_reopens_the_tool_with_new_data(qtbot, services, window, backup, monkeypatch):
    services.tool_context("tone_checker").data.set("estilo", "Estilo antigo")
    old = window.open_tool("tone_checker")
    assert "Estilo antigo" in _texts(old)
    closed = []
    monkeypatch.setattr(old, "shutdown", lambda: closed.append(shiboken6.isValid(old)))
    settings = window.open_settings()
    monkeypatch.setattr(dialogs, "ask_password", lambda *a, **k: PASSWORD)
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    settings.restore_data(backup)
    qtbot.waitUntil(lambda: "tool:tone_checker" not in window.pages)
    _delete_dropped_pages()
    assert closed == [True] and not shiboken6.isValid(old)
    shown = _texts(window.open_tool("tone_checker"))
    assert "Estilo do backup" in shown and "Estilo antigo" not in shown


def test_page_that_fails_to_close_does_not_keep_the_others(window, monkeypatch):
    closed = []

    def broken() -> None:
        raise RuntimeError("falhou")

    monkeypatch.setattr(window.open_tool("qr_code"), "shutdown", broken)
    monkeypatch.setattr(window.open_tool("proofreader"), "shutdown", lambda: closed.append(1))
    window.open_settings()
    window.reload_pages()
    assert closed == [1]
    assert list(window.pages) == ["settings"]


@pytest.mark.parametrize(("tool_id", "work"), [("transcricao", "transcribe"), ("conversor", "run")])
def test_running_work_is_cancelled_without_calling_the_page(
    services, window, tmp_path, monkeypatch, tool_id, work
):
    ui = importlib.import_module(f"featherbox.tools.{tool_id}.ui")
    started, cancelled = threading.Event(), threading.Event()

    def slow(*args, cancel, **kwargs):
        started.set()
        if cancel.wait(20):
            cancelled.set()
        raise ui.logic.Cancelled("cancelado")

    monkeypatch.setattr(ui.logic, work, slow)
    source = tmp_path / "arquivo.png"
    source.write_bytes(b"x")
    if tool_id == "transcricao":
        monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
        monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
        monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    problems = []

    async def main():
        asyncio.get_running_loop().set_exception_handler(lambda _, info: problems.append(info))
        page = window.open_tool(tool_id)
        if tool_id == "transcricao":
            page.set_source(source)
        else:
            page.set_sources([source])
        page.start()
        task = page.task
        assert await asyncio.to_thread(started.wait, 20)
        assert services.hub.signals[tool_id].level == "busy"
        window.open_settings()
        window.reload_pages()
        _delete_dropped_pages()
        assert not shiboken6.isValid(page)
        assert services.hub.signals == {}
        await asyncio.wait([task], timeout=20)
        await asyncio.sleep(0)
        assert task.done() and not services._tasks

    asyncio.run(main())
    assert cancelled.is_set()
    assert problems == []
    assert list(services.paths.temp.iterdir()) == []
    assert services.trash.count_pending() == 0
