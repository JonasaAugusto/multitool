"""Atualização na tela: aviso, Configurações, bandeja, tempos, espera e saída do app."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit

from featherbox import __version__
from featherbox import app as application
from featherbox.core import update_source
from featherbox.core.context import TOOL_TASK
from featherbox.core.update_manifest import Release
from featherbox.services import updater as updater_module
from featherbox.services.backup import BackupManager
from featherbox.services.updater import Updater, UpdateState
from featherbox.ui import update_view
from featherbox.ui.settings_page import SettingsPage
from featherbox.ui.update_view import UNFINISHED, UPDATED, UpdateCenter
from featherbox_kit.events import Event

NEW = UpdateState("available", "9.1.0", "Corrige <b>tudo</b>.\nMais rápido.")
OPEN_STATES = ["available", "failed", "downloading", "waiting", "installing"]


class FakeUpdater:
    """O mesmo contrato do Updater, com os estados dados pelo teste."""

    def __init__(self) -> None:
        self.state = UpdateState()
        self.changed = Event()
        self.calls: list = []

    async def check(self, manual=False):
        self.calls.append(("check", manual))

    async def install(self):
        self.calls.append("install")

    def cancel(self):
        self.calls.append("cancel")

    def give(self, kind: str, **values) -> None:
        base = NEW if kind in OPEN_STATES else UpdateState()
        self.state = replace(base, kind=kind, **values)
        self.changed.emit(self.state)

    def find(self, kind: str, manual: bool = False, **values) -> None:
        self.give("checking", manual=manual)
        self.give(kind, manual=manual, **values)


@pytest.fixture
def opened(monkeypatch):
    seen = []
    monkeypatch.setattr(update_view.QDesktopServices, "openUrl", lambda u: seen.append(u.url()))
    return seen


@pytest.fixture
def spoken(monkeypatch):
    texts = []
    monkeypatch.setattr(update_view, "announce", lambda widget, text: texts.append(text))
    return texts


@pytest.fixture
def shell(qtbot, services, monkeypatch, loop, spoken):
    monkeypatch.setattr(application.QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    services.settings.update(login_enabled=False)
    result = application.Shell(QApplication.instance(), services, asyncio.Event())
    result.notified = []
    monkeypatch.setattr(result.tray, "notify", lambda *args: result.notified.append(args))
    result.window.show()
    yield result
    if result.updates:
        result.updates.close()
    result.window.allow_close = True
    result.tray.close()
    result.window.close()


@pytest.fixture
def center(shell):
    shell.updates = UpdateCenter(
        shell.services, FakeUpdater(), shell.window, shell.tray, shell.show_window, "9.0.0"
    )
    shell.window.updates = shell.updates
    return shell.updates


@pytest.fixture
def card(shell, center):
    return shell.window.open_settings().updates


def turn(loop) -> None:
    loop.run_until_complete(asyncio.sleep(0))


def shown(widget) -> str:
    labels = [label.text() for label in widget.findChildren(QLabel) if not label.isHidden()]
    return "\n".join(labels)


# -- os três lugares, estado por estado ----------------------------------------------
@pytest.mark.parametrize(
    ("kind", "values", "row", "tray", "notice"),
    [
        ("idle", {}, "Você está na versão 9.0.0", "Verificar atualizações", None),
        ("checking", {}, "Você está na versão 9.0.0", "Procurando atualizações…", None),
        ("none", {}, "Você está na versão 9.0.0", "Verificar atualizações", None),
        ("check_error", {}, "Você está na versão 9.0.0", "Verificar atualizações", None),
        ("available", {}, "Nova versão 9.1.0 disponível", "Atualizar agora (9.1.0)", "9.1.0"),
        ("downloading", {"percent": 42}, "Baixando: 42%", "versão 9.1.0: 42%", "Baixando: 42%"),
        ("waiting", {"message": "Conversor"}, "Conversor", "esperando", "terminar: Conversor"),
        ("installing", {}, "Instalando", "Instalando a atualização…", "fechar e abrir"),
        ("failed", {"message": "Sem espaço."}, "Sem espaço.", "Atualizar agora", "Sem espaço."),
    ],
)
def test_every_state_in_the_three_places(shell, center, card, kind, values, row, tray, notice):
    center.updater.find("available")
    assert center.notice.isVisible()
    center.updater.give(kind, **values)
    assert row in shown(card)
    assert tray in shell.tray.update_action.text() and shell.tray.update_action.isVisible()
    assert center.notice.isVisible() == (notice is not None)
    if notice:
        assert notice in shown(center.notice)


def test_buttons_follow_the_state(center, card):
    updater = center.updater
    assert card.check_button.text() == "Procurar atualizações" and card.update_button.isHidden()
    updater.give("checking", manual=True)
    assert card.check_button.text() == "Procurando…" and card.check_button.isEnabled()
    updater.give("none")
    assert card.check_button.text() == "Featherbox 9.0.0 · Atualizado"
    assert "Procurar de novo" in card.check_button.accessibleName()
    updater.give("available")
    assert card.check_button.isHidden() and card.update_button.isEnabled()
    updater.give("downloading")
    for place in (card, center.notice):
        assert not place.update_button.isEnabled() and place.cancel_button.isEnabled()
    updater.give("installing")
    for place in (card, center.notice):
        assert not place.cancel_button.isEnabled()
    updater.give("failed", message="x")
    for place in (card, center.notice):
        assert place.update_button.text() == "Tentar de novo" and place.update_button.isEnabled()


def test_buttons_reach_the_updater(center, card, loop):
    calls = center.updater.calls
    card.check_button.click()
    turn(loop)
    assert calls == [("check", True)]
    center.install()  # sem versão nova não há o que instalar
    turn(loop)
    assert calls == [("check", True)]
    center.updater.find("available")
    card.update_button.click()
    turn(loop)
    assert calls.pop() == "install"
    center.notice.update_button.click()
    turn(loop)
    assert calls.pop() == "install"
    center.updater.give("downloading")
    card.cancel_button.click()
    center.notice.cancel_button.click()
    assert calls[-2:] == ["cancel", "cancel"]


def test_notes_are_plain_text(center):
    center.updater.find("available")
    assert center.notice.notes.text() == NEW.notes
    for label in center.notice.findChildren(QLabel):
        assert label.textFormat() == Qt.TextFormat.PlainText


def test_automatic_answers_are_silent_and_manual_ones_are_not(shell, center, card, spoken):
    center.updater.find("none")
    center.updater.find("check_error", message="Sem internet.")
    assert not spoken and not shell.notified and not center.notice.isVisible()
    assert "Sem internet." not in shown(card)
    center.updater.find("check_error", manual=True, message="Sem internet.")
    assert spoken == ["Sem internet."] and "Sem internet." in shown(card)
    center.updater.find("none", manual=True)
    assert spoken[-1] == "Você já está na versão mais recente (9.0.0)."
    assert spoken[-1] in shown(card) and not shell.notified


def test_tray_searches_and_answers_there(shell, center, loop):
    shell.window.hide()
    shell.tray.update_action.trigger()
    turn(loop)
    assert center.updater.calls == [("check", True)]
    center.updater.find("none", manual=True)
    assert shell.notified == [("Featherbox", "Você já está na versão mais recente (9.0.0).")]
    center.updater.find("none", manual=True)  # esta não veio da bandeja
    assert len(shell.notified) == 1


# -- aviso ---------------------------------------------------------------------------
def test_later_closes_until_the_next_search(shell, center, card):
    center.updater.find("available")
    center.notice.later_button.click()
    assert not center.notice.isVisible() and card.update_button.isEnabled()
    assert "9.1.0" in shell.tray.update_action.text()
    center.updater.give("downloading")
    center.updater.give("available")  # cancelado: não é outra procura
    assert not center.notice.isVisible()
    center.updater.find("available")
    assert center.notice.isVisible()


def test_notice_does_not_take_the_focus_nor_the_typing(shell, center, card, qtbot):
    field = shell.window.pages["settings"].widget().password
    shell.window.activateWindow()
    field.setFocus()
    qtbot.keyClicks(field, "abc")
    center.updater.find("available")
    assert center.notice.isVisible() and not center.notice.isModal()
    assert shell.window.frameGeometry().contains(center.notice.geometry())
    assert center.notice.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert QApplication.activeWindow() is not center.notice and field.hasFocus()
    qtbot.keyClicks(field, "def")
    assert field.text() == "abcdef"
    for item in (center.notice.update_button, center.notice.later_button):
        assert not item.autoDefault() and not item.isDefault()


def test_notice_waits_for_a_free_window(shell, center, qtbot):
    box = QDialog(shell.window)
    box.setModal(True)
    box.show()
    center.updater.find("available")
    assert not center.notice.isVisible()
    box.close()
    center.place_notice()
    assert center.notice.isVisible()
    center.notice.reject()

    shell.window.root.setCurrentWidget(shell.window.login_page)
    center.updater.find("available")
    assert not center.notice.isVisible() and center._watch.isActive()
    shell.window.root.setCurrentWidget(shell.window.shell)
    center.place_notice()
    assert center.notice.isVisible() and not shell.notified


def test_hidden_window_gets_one_notification_per_version(shell, center):
    shell.window.hide()
    for _ in range(3):
        center.updater.find("available")
    assert len(shell.notified) == 1 and "9.1.0" in shell.notified[0][1]
    assert not center.notice.isVisible()
    center.updater.find("available", version="9.2.0")
    assert len(shell.notified) == 2
    center.updater.give("failed", message="Sem espaço.", version="9.2.0")
    assert "Sem espaço." in shell.notified[2][1]
    shell.window.show()
    center.place_notice()
    assert center.notice.isVisible()
    shell.window.hide()
    center.place_notice()
    assert not center.notice.isVisible() and center._wanted


def test_tray_offer_opens_the_notice_that_warns_before_closing(shell, center, loop):
    shell.window.hide()
    center.updater.find("available")
    shell.tray.update_action.trigger()
    turn(loop)
    assert shell.window.isVisible() and center.notice.isVisible()
    assert "texto ainda não salvo nas telas se perde" in shown(center.notice)
    assert center.notice.focusWidget() is center.notice.update_button
    assert "install" not in center.updater.calls


def test_running_services_are_listed(shell, center):
    shell.services.tool_context("ping").set_signal("ok", "Ping ligado: 2 no ar")
    center.updater.find("available")
    assert "Em execução: Ping ligado: 2 no ar" in shown(center.notice)


def test_progress_keeps_the_size_and_is_announced(center, spoken):
    center.updater.find("available")
    height = center.notice.height()
    del spoken[:]
    for percent in range(0, 101, 5):
        center.updater.give("downloading", percent=percent)
        assert center.notice.height() == height
    assert center.notice.bar.value() == 100 and center.notice.bar.accessibleName()
    center.updater.give("waiting", message="Conversor")
    assert center.notice.height() == height
    assert len(spoken) == 6 and "Conversor" in spoken[-1]


def test_keyboard_focus_goes_to_cancel_and_back(shell, center, card):
    shell.window.activateWindow()
    center.updater.give("available")
    card.update_button.setFocus()
    center.updater.give("downloading")
    assert card.cancel_button.hasFocus()


# -- cópia que não se atualiza -----------------------------------------------------------
def test_portable_copy_only_shows_the_download_page(shell, opened):
    card = shell.window.open_settings().updates
    assert "Esta cópia não se atualiza sozinha." in shown(card)
    assert not shell.tray.update_action.isVisible() and not hasattr(card, "automatic")
    card.page_button.click()
    assert opened == [update_source.PAGE_URL]


# -- tempos ------------------------------------------------------------------------------
def test_searches_after_opening_and_every_twelve_hours(center, card, loop, services):
    first, again = center._first, center._again
    assert (first.interval(), again.interval()) == (10_000, 12 * 60 * 60 * 1000)
    assert not first.isActive()  # nada antes de start
    center.start(None)
    assert first.isActive() and first.isSingleShot() and again.isActive()
    first.timeout.emit()
    again.timeout.emit()
    turn(loop)
    assert center.updater.calls == [("check", False)] * 2

    assert card.automatic.isChecked() and "endereço IP" in shown(card)
    card.automatic.setChecked(False)
    assert not first.isActive() and not again.isActive()
    assert services.settings.get_state(update_view.AUTO) is False
    center.start(None)
    assert not first.isActive()
    card.check_button.click()
    turn(loop)
    assert center.updater.calls[-1] == ("check", True)
    card.automatic.setChecked(True)
    assert first.isActive() and again.isActive()


# -- depois da troca -----------------------------------------------------------------------
def test_updated_is_said_once(center, card):
    center.start("9.0.0")
    assert center.state.kind == UPDATED and center.notice.isVisible()
    assert "Atualizado para a versão 9.0.0." in shown(center.notice)
    assert center.notice.update_button.isHidden()
    center.updater.find("none")  # a procura automática não apaga o aviso
    assert center.notice.isVisible()
    center.notice.later_button.click()
    assert center.state.kind == "none" and not center.notice.isVisible()


def test_unfinished_update_offers_to_try_again(center, card, loop):
    center.start("9.1.0")
    text = "A atualização não terminou. O app continua na versão 9.0.0."
    assert center.state.kind == UNFINISHED
    assert text.replace("terminou. ", "terminou\n") in shown(center.notice) and text in shown(card)
    center.notice.update_button.click()
    turn(loop)
    assert center.updater.calls == [("check", True)]
    center.updater.find("available", manual=True)
    assert "9.1.0" in shown(center.notice) and center.state.kind == "available"


# -- trabalho em andamento e saída ------------------------------------------------------------
def test_current_work_names_what_is_running(shell, services, loop, qtbot):
    assert shell.current_work() == ""
    context = services.tool_context("qr_code")

    async def scenario():
        gate = asyncio.Event()
        task = context.run_async(gate.wait())
        assert task.get_name().startswith(TOOL_TASK)
        assert shell.current_work() == services.registry.get("qr_code").name
        other = services.run_async(gate.wait())
        gate.set()
        await task
        assert shell.current_work() == "uma tarefa do app"
        await other
        await asyncio.sleep(0)

    loop.run_until_complete(scenario())
    assert shell.current_work() == ""
    context.set_signal("ok", "Ligado")
    assert shell.current_work() == ""
    context.set_signal("busy", "Convertendo arquivos")
    assert shell.current_work() == "Convertendo arquivos"
    context.clear_signal()
    box = QDialog(shell.window)
    box.setWindowTitle("Salvar como")
    box.setModal(True)
    box.show()
    assert "Salvar como" in shell.current_work()
    box.close()


def test_backup_in_progress_is_work(shell, monkeypatch, loop):
    monkeypatch.setattr(BackupManager, "drive_ready", property(lambda self: True))
    seen = []

    def upload(self, only_linked):
        seen.append(shell.current_work())

    monkeypatch.setattr(BackupManager, "backup_to_drive", upload)
    loop.run_until_complete(shell.auto.run())
    assert seen == ["o backup no Google Drive"] and shell.current_work() == ""


@pytest.fixture
def real(shell, tmp_path, monkeypatch):
    """O Updater de verdade, sem rede e sem abrir nenhum programa."""
    release = Release("9.1.0", "Notas", "https://x", 10, "0" * 64, 20)
    started = []

    class Package:
        path = tmp_path / "atualizacao" / "Featherbox-Setup.exe"

        def close(self, remove):
            started.append(("fechado", remove))

    def fetch(*args):
        Package.path.parent.mkdir(exist_ok=True)
        return Package()

    monkeypatch.setattr(update_source, "PUBLIC_KEYS", ("chave",))
    monkeypatch.setattr(updater_module, "_find_release", lambda: release)
    monkeypatch.setattr(updater_module, "_fetch_installer", fetch)
    monkeypatch.setattr(updater_module, "BUSY_INTERVAL", 0.01)
    monkeypatch.setattr(updater_module, "start_detached", lambda *args: started.append("aberto"))
    shell.attach_updates(tmp_path)
    shell.started = started
    return shell


async def reach(updater: Updater, kind: str) -> None:
    async with asyncio.timeout(10):
        while updater.state.kind != kind:
            await asyncio.sleep(0.01)


def test_waits_for_the_work_then_closes_the_app_with_the_last_backup(real, monkeypatch, loop):
    sent = []
    monkeypatch.setattr(BackupManager, "drive_ready", property(lambda self: True))
    monkeypatch.setattr(BackupManager, "backup_to_drive", lambda self, only_linked: sent.append(1))
    updater = real.updates.updater
    context = real.services.tool_context("qr_code")

    async def scenario():
        real.updates.check(manual=True)
        await reach(updater, "available")
        context.set_signal("busy", "Convertendo arquivos")
        real.updates.notice.update_button.click()
        await reach(updater, "waiting")
        assert "Convertendo arquivos" in shown(real.updates.notice)
        await asyncio.sleep(0.05)
        assert real.started == [] and not real.quitting
        context.clear_signal()
        async with asyncio.timeout(20):
            await real.done.wait()

    loop.run_until_complete(scenario())
    assert real.started == ["aberto", ("fechado", False)] and sent == [1] and real.quitting


def test_app_stays_open_when_the_installer_does_not_start(real, monkeypatch, loop):
    def refuse(*args):
        raise OSError("bloqueado")

    monkeypatch.setattr(updater_module, "start_detached", refuse)

    async def scenario():
        real.updates.check(manual=True)
        await reach(real.updates.updater, "available")
        real.updates.install()
        await reach(real.updates.updater, "failed")

    loop.run_until_complete(scenario())
    assert not real.quitting and "continua funcionando" in shown(real.updates.notice)


def test_leaving_while_it_waits_gives_up_the_update(real, loop):
    async def scenario():
        real.updates.check(manual=True)
        await reach(real.updates.updater, "available")
        real.services.tool_context("qr_code").set_signal("busy", "Convertendo")
        real.updates.install()
        await reach(real.updates.updater, "waiting")
        await real.quit()

    loop.run_until_complete(scenario())
    assert real.started == [("fechado", True)] and not real.updates._tasks


def test_attaching_reports_the_result_of_the_last_change(shell, tmp_path, monkeypatch):
    (tmp_path / "atualizacao").mkdir()
    (tmp_path / "atualizacao" / "versao-esperada.txt").write_text(__version__, "ascii")
    shell.attach_updates(tmp_path)
    assert shell.updates.state.kind == UPDATED and not (tmp_path / "atualizacao").exists()
    shell.updates.close()
    shell.attach_updates(tmp_path)
    assert shell.updates.state.kind == "idle"


# -- main ----------------------------------------------------------------------------------
@pytest.mark.parametrize("installed", [True, False])
@pytest.mark.parametrize("keys", [("chave",), ()])
def test_only_the_installed_app_with_keys_looks_for_updates(
    monkeypatch, tmp_path, services, installed, keys, loop
):
    """main monta o atualizador; o resto do app não sabe se foi instalado."""
    attached, removed, later, soon = [], [], [], []

    class FakeLoop:
        def __init__(self, app):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def call_later(self, seconds, *args):
            later.append((seconds, args))

        def call_soon(self, work):
            soon.append(work)

        call_soon_threadsafe = staticmethod(lambda *args: None)

        def run_until_complete(self, work):
            work.close()

    class FakeShell:
        def __init__(self, *args):
            self.quitting = True

        def start(self):
            pass

        def show_window(self):
            pass

        def attach_updates(self, root):
            attached.append(root)

    import qasync

    monkeypatch.setattr(qasync, "QEventLoop", FakeLoop)
    monkeypatch.setattr(application.asyncio, "set_event_loop", lambda value: None)
    monkeypatch.setattr(application, "Shell", FakeShell)
    monkeypatch.setattr(application, "setup_logging", lambda folder: None)
    monkeypatch.setattr(application, "default_data_dir", lambda: tmp_path / "perfil")
    opened = []
    monkeypatch.setattr(
        application, "create_services", lambda folder, **how: opened.append(how) or services
    )
    monkeypatch.setattr(updater_module, "installed_root", lambda: tmp_path if installed else None)
    monkeypatch.setattr(application, "remove_previous", removed.append)
    monkeypatch.setattr(update_source, "PUBLIC_KEYS", keys)
    monkeypatch.setattr(application.sys, "excepthook", application.sys.excepthook)
    (tmp_path / "perfil").mkdir()
    assert application.main([]) == 0
    assert attached == ([tmp_path] if installed and keys else [])
    assert [seconds for seconds, _ in later] == ([30] if installed else [])
    # Certificados e .env ficam para depois da janela, na primeira volta do laço.
    assert opened == [{"warm": False}] and soon == [services.warm_up]
    assert (tmp_path / "perfil" / "versao.txt").read_text() == __version__


def test_previous_version_is_removed_in_the_background(monkeypatch, tmp_path, loop):
    removed = []
    monkeypatch.setattr(application, "remove_previous", removed.append)
    application._remove_previous(loop, tmp_path)
    loop.run_until_complete(asyncio.sleep(0.2))
    assert removed == [tmp_path]


def test_second_instance_leaves_before_copying_or_searching(monkeypatch, tmp_path):
    monkeypatch.setattr(application, "default_data_dir", lambda: tmp_path)
    monkeypatch.setattr(application.SingleInstance, "acquire", lambda self: False)
    for name in ("copy_data", "Shell", "create_services"):
        monkeypatch.setattr(application, name, lambda *args: pytest.fail("não devia"))
    assert application.main([]) == 0


def test_settings_page_without_updates_is_the_default(qtbot, shell):
    page = SettingsPage(shell.services, shell.auto)
    qtbot.addWidget(page)
    assert page.updates.center is None and page.findChildren(QLineEdit)
