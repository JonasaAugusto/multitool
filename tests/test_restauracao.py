"""Backup restaurado com ferramentas abertas: quem usa os dados é avisado."""

from __future__ import annotations

import pytest

from featherbox.services.backup import BackupError, BackupManager, WrongPasswordError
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
