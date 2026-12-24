"""Cartão "Chaves e tokens": estados, confirmação, cópia, importação do .env e falhas do arquivo."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtWidgets import QAbstractButton, QLabel, QLineEdit, QMessageBox, QWidget

from conftest import FakeProtector
from featherbox import app as application
from featherbox.core import context
from featherbox.core.context import create_services
from featherbox.core.credentials import SERVICES, CredentialStore
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui import credentials_card, dialogs
from featherbox.ui.credentials_card import MASK, CredentialsCard, ImportDialog, read_env
from featherbox.ui.settings_page import SettingsPage

VALUE = "valor-inventado-0123456789"
PASSWORD = "senha de teste longa"
LLMS = ["deepseek_api_key", "openai_api_key", "anthropic_api_key", "gemini_api_key"]
LLMS.append("openrouter_api_key")


class FakeClipboard:
    def __init__(self) -> None:
        self.data = QMimeData()

    def setMimeData(self, data):
        self.data = data

    def mimeData(self):
        return self.data

    def text(self):
        return self.data.text()

    def clear(self):
        self.data = QMimeData()


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    """As variáveis do computador não entram nos testes."""
    for service in SERVICES:
        if service.env:
            monkeypatch.delenv(service.env, raising=False)


@pytest.fixture
def answers(monkeypatch):
    """Perguntas feitas; a resposta é sim até ``answers.reply`` mudar."""

    class Answers(list):
        reply = True

    asked = Answers()

    def confirm(parent, title, text, action="Confirmar", refuse="Cancelar"):
        asked.append((title, text))
        return asked.reply

    monkeypatch.setattr(dialogs, "confirm", confirm)
    return asked


@pytest.fixture
def make_card(qtbot):
    def factory(services) -> CredentialsCard:
        card = CredentialsCard(services, clipboard=FakeClipboard())
        qtbot.addWidget(card)
        card.show()
        return card

    return factory


@pytest.fixture
def card(make_card, services):
    return make_card(services)


def type_in(row, *values: str) -> None:
    row.edit()
    for entry, value in zip(row.inputs, values, strict=True):
        entry.setText(value)
    row.save()


def shown(widget: QWidget) -> str:
    """Tudo que a tela, as dicas e o leitor de tela mostram."""
    texts = []
    for item in [widget, *widget.findChildren(QWidget)]:
        texts += [item.toolTip(), item.accessibleName(), item.accessibleDescription()]
        texts += [item.whatsThis(), item.statusTip()]
        if isinstance(item, (QLabel, QAbstractButton)):
            texts.append(item.text())
        if isinstance(item, QLineEdit):
            texts += [item.placeholderText(), item.displayText(), item.text()]
    return "\n".join(texts)


def break_file(services) -> None:
    services.settings.set_secret("openai_api_key", VALUE)
    services.credentials._disconnect()
    services.paths.credentials.write_bytes(b"isto nao e um banco " * 400)


# -- guardar, trocar, apagar ------------------------------------------------------
@pytest.mark.parametrize("id", LLMS)
def test_each_service_is_added_replaced_and_deleted(card, services, answers, id):
    row = card.rows[id]
    assert row.state.text() == "Sem chave." and row.edit_button.text() == "Adicionar"
    assert row.delete_button.isHidden() and row.copy_buttons[0].isHidden()
    type_in(row, f"  {VALUE}\n")
    assert services.settings.get_secret(id) == VALUE and not answers
    assert not row.inputs and row.editor.isHidden()
    assert row.state.text().startswith(MASK) and row.edit_button.text() == "Trocar"
    assert VALUE not in shown(card) and VALUE[:6] not in shown(card)

    answers.reply = False
    type_in(row, "outro")
    row.delete()
    assert services.settings.get_secret(id) == VALUE and len(answers) == 2
    answers.reply = True
    row.save()
    assert services.settings.get_secret(id) == "outro"
    row.delete()
    assert services.settings.get_secret(id) is None and row.state.text() == "Sem chave."


def test_card_says_what_is_used_and_what_is_only_kept(card, services):
    for id in LLMS:
        text = shown(card.rows[id])
        assert ("Usada pelas ferramentas de IA." in text) == (id == "deepseek_api_key")
        assert ("Nenhuma ferramenta do Featherbox usa" in text) == (id != "deepseek_api_key")
        services.settings.set_secret(id, VALUE)
    card.refresh()
    assert card.rows["deepseek_api_key"].state.text() == f"{MASK}  Em uso: guardada no app."
    assert card.rows["openai_api_key"].state.text() == f"{MASK}  Guardada no app."


def test_origin_from_the_environment_and_from_the_env_file(make_card, make_services, monkeypatch):
    services = make_services(deepseek_api_key=VALUE)
    monkeypatch.setenv("OPENAI_API_KEY", VALUE)
    card = make_card(services)
    deepseek, openai = card.rows["deepseek_api_key"], card.rows["openai_api_key"]
    assert deepseek.state.text() == "Em uso: vem do arquivo .env (DEEPSEEK_API_KEY)."
    assert openai.state.text() == "Vem do ambiente (OPENAI_API_KEY)."
    assert deepseek.edit_button.text() == "Adicionar" and deepseek.delete_button.isHidden()
    monkeypatch.setenv("DEEPSEEK_API_KEY", VALUE)
    card.refresh()
    assert deepseek.state.text() == "Em uso: vem do ambiente (DEEPSEEK_API_KEY)."
    assert VALUE not in shown(card)


@pytest.mark.parametrize(
    ("typed", "message"),
    [("  ", "Cole"), ("a\nb", "quebra"), ("a\u2028b", "quebra"), ("ç" * 9000, "16 KB")],
)
def test_bad_value_is_refused_and_kept_in_the_field(card, services, typed, message):
    row = card.rows["openai_api_key"]
    type_in(row, typed)
    assert message in row.message.text() and row.inputs
    assert services.credentials.items() == []


def test_google_client_is_saved_together(card, services, answers):
    row = card.rows["google_client"]
    type_in(row, "id-inventado", "")
    assert services.credentials.items() == [] and row.inputs
    row.inputs[1].setText(VALUE)
    row.save()
    assert services.resolve("google_client_id") == ("id-inventado", "app")
    assert services.resolve("google_client_secret") == (VALUE, "app")
    assert "ID e segredo guardados no app" in row.state.text() and VALUE not in shown(card)
    services.settings.set_secret("google_client_secret", None)
    card.refresh()
    assert row.state.text() == "Falta o segredo do cliente."
    row.delete()
    assert services.credentials.items() == []


def test_google_client_from_two_places_is_pointed_out(make_card, make_services):
    services = make_services(google_client_id="x", google_client_secret="y")
    services.settings.set_secret("google_client_id", "z")
    card = make_card(services)
    assert "lugares diferentes" in card.rows["google_client"].state.text()


def test_other_keys_have_a_free_name(card, services, answers, make_card):
    card.new_value.setText(VALUE)
    card.add_other()
    assert "nome" in card.message.text() and services.credentials.items() == []
    card.new_name.setText("<b>Mistral</b>")
    card.add_other()
    (item,) = services.credentials.items()
    row = card.rows[item.id]
    assert item.label == "<b>Mistral</b>" and services.credentials.get(item.id) == VALUE
    assert card.new_name.text() == card.new_value.text() == "" and VALUE not in shown(card)
    labels = [label for label in row.findChildren(QLabel) if "Mistral" in label.text()]
    assert labels and all(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
    type_in(row, "outro")
    assert services.credentials.get(item.id) == "outro"
    assert services.credentials.items()[0].label == "<b>Mistral</b>"
    assert item.id in make_card(services).rows
    row.delete()
    assert services.credentials.items() == [] and item.id not in card.rows


def test_copy_goes_through_the_private_clipboard_and_is_cleared(card, services):
    services.settings.set_secret("openai_api_key", VALUE)
    card.refresh()
    row = card.rows["openai_api_key"]
    row.copy_buttons[0].click()
    board = card.clipboard._clipboard
    assert board.text() == VALUE and any("History" in name for name in board.data.formats())
    assert "20 segundos" in row.message.text() and VALUE not in shown(card)
    card.clipboard.clear_now()
    assert board.text() == "" and "já saiu" in row.message.text()
    row.copy_buttons[0].click()
    card.shutdown()
    assert board.text() == ""


def test_account_and_password_are_only_a_state(card, services):
    services.settings.set_secret("google_token", VALUE)
    card.refresh()
    text = card.automatic.text()
    assert "conta Google (conectada)" in text and "backup (não definida)" in text
    assert "google_token" not in card.rows and "backup_key" not in card.rows


def test_keyboard_opens_saves_and_gives_the_focus_back(card, services, qtbot):
    row = card.rows["openai_api_key"]
    card.activateWindow()
    row.edit_button.setFocus()
    qtbot.keyClick(row.edit_button, Qt.Key.Key_Space)
    assert row.inputs[0].hasFocus() and row.inputs[0].echoMode() == QLineEdit.EchoMode.Password
    qtbot.keyClicks(row.inputs[0], "abc")
    qtbot.keyClick(row.inputs[0], Qt.Key.Key_Escape)
    assert not row.inputs and row.edit_button.hasFocus()
    row.edit()
    qtbot.keyClicks(row.inputs[0], "abc")
    qtbot.keyClick(row.inputs[0], Qt.Key.Key_Return)
    assert services.settings.get_secret("openai_api_key") == "abc" and row.edit_button.hasFocus()


def test_every_button_says_which_service_it_belongs_to(card, services):
    for id in LLMS:
        services.settings.set_secret(id, VALUE)
    card.refresh()
    for row in card.rows.values():
        for item in row.findChildren(QAbstractButton):
            assert row.title in item.accessibleName()


# -- arquivo com problema -----------------------------------------------------------
def test_damaged_file_is_explained_and_replaced_only_by_choice(make_card, services, answers):
    break_file(services)
    before = services.paths.credentials.read_bytes()
    card = make_card(services)
    assert "danificado" in card.problem.text() and not card.start_over_button.isHidden()
    assert not card.rows["openai_api_key"].edit_button.isEnabled()
    answers.reply = False
    card.start_over_button.click()
    assert services.paths.credentials.read_bytes() == before
    answers.reply = True
    card.start_over_button.click()
    (kept,) = services.paths.root.glob("chaves-anterior-*.sqlite3")
    assert kept.read_bytes() == before and kept.name in card.message.text()
    assert card.problem.isHidden() and card.start_over_button.isHidden()
    type_in(card.rows["openai_api_key"], VALUE)
    assert services.settings.get_secret("openai_api_key") == VALUE


def test_unreadable_keys_can_be_typed_again_or_started_over(make_card, services, answers):
    services.settings.set_secret("openai_api_key", VALUE)
    services.credentials.add_other("Nome", VALUE)
    conn = sqlite3.connect(services.paths.credentials)
    with conn:
        conn.execute("UPDATE credentials SET value = zeroblob(40)")
    conn.close()
    card = make_card(services)
    row = card.rows["openai_api_key"]
    assert "não pode ser lida" in row.state.text() and row.copy_buttons[0].isHidden()
    assert not card.start_over_button.isHidden()
    type_in(row, VALUE)
    assert row.state.text().startswith(MASK) and card.start_over_button.isHidden()
    assert "ilegível" in shown(card)


def test_refused_write_shows_the_reason_and_keeps_what_was_typed(card, monkeypatch):
    def refuse(*args):
        raise sqlite3.OperationalError("disco cheio")

    monkeypatch.setattr(CredentialStore, "_seal", refuse)
    row = card.rows["openai_api_key"]
    type_in(row, VALUE)
    assert "Não foi possível" in row.message.text() and row.inputs[0].text() == VALUE
    card.new_name.setText("Nome")
    card.new_value.setText(VALUE)
    card.add_other()
    assert "Não foi possível" in card.message.text() and card.new_value.text() == VALUE


@pytest.fixture
def page(qtbot, services):
    result = SettingsPage(services, AutoBackup(BackupManager(services)))
    qtbot.addWidget(result)
    return result


FIT = """
import asyncio, sys
from pathlib import Path
from PySide6.QtGui import QFontDatabase
from conftest import FakeProtector, make_env
from featherbox.app import create_qt_app
from featherbox.core.context import create_services
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui import theme
from featherbox.ui.main_window import MainWindow

app = create_qt_app()
for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
    QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{name}")
services = create_services(Path(sys.argv[1]), protector=FakeProtector(), env=make_env())
services.settings.update(login_enabled=False)
theme.apply_theme(app, "fluent", "dark", services.paths.theme_cache)
window = MainWindow(services, AutoBackup(BackupManager(services)))
window.allow_close = True
window.resize(window.minimumSize())
window.show()
window.open_settings().credentials.rows["google_client"].edit()
for _ in range(20):
    app.processEvents()
extra = window.pages["settings"].horizontalScrollBar().maximum()
window.shutdown()
services.shutdown()
assert window.width() == 760 and extra == 0, (window.width(), extra)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="fonte do Windows")
def test_settings_fit_the_narrowest_window(tmp_path):
    """Em outro processo: o tema e a fonte valem para o programa inteiro."""
    root = Path(__file__).parents[1]
    command = [sys.executable, "-c", FIT, str(tmp_path)]
    env = {**os.environ, "PYTHONPATH": str(root)}
    done = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_backup_password_that_cannot_be_kept(page, services):
    break_file(services)
    page.password.setText(PASSWORD)
    page.password_again.setText(PASSWORD)
    page.set_password()
    assert "não foi guardada" in page.backup_status.text()
    assert "danificado" in page.backup_status.text() and page.password.text() == PASSWORD


def test_restored_data_is_shown_even_if_the_password_cannot_be_kept(
    page, services, make_services, answers, monkeypatch, qtbot
):
    origin = make_services("origem")
    origin.settings.update(ping_interval_minutes=33)
    manager = BackupManager(origin)
    manager.set_password(PASSWORD, n=2**12)
    data = manager.export()
    break_file(services)
    warned = []
    services.hub.data_restored.subscribe(lambda: warned.append(1))
    monkeypatch.setattr(dialogs, "ask_password", lambda *args: PASSWORD)
    with qtbot.waitSignal(page.restored):
        page.restore_data(data)
    assert page.interval.value() == 33 and warned == [1]
    text = page.backup_status.text()
    assert text.startswith("Backup restaurado (") and "Só a senha de recuperação" in text
    assert page.backup_status.property("level") == "warn"


@pytest.mark.parametrize("choice", [True, False])
def test_app_offers_a_way_out_when_no_key_can_be_read(make_services, answers, monkeypatch, choice):
    services, other = make_services(), make_services("outro")
    services.settings.set_secret("openai_api_key", VALUE)
    paths = services.paths
    services.shutdown()
    paths.key_file.write_bytes(other.paths.key_file.read_bytes())
    before = paths.credentials.read_bytes()
    monkeypatch.setattr(context, "DpapiProtector", FakeProtector)
    answers.reply = choice
    opened = application.open_data(paths.root)
    assert len(answers) == 1 and "Nada foi apagado" in answers[0][1]
    if choice:
        (kept,) = paths.root.glob("chaves-anterior-*.sqlite3")
        assert kept.read_bytes() == before and opened.credentials.available
        opened.shutdown()
    else:
        assert opened is None and paths.credentials.read_bytes() == before


def test_leaving_is_the_default_answer(qtbot, monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: seen.append(box.defaultButton().text()))
    dialogs.confirm(None, "t", "x", "Começar um arquivo novo")
    dialogs.confirm(None, "t", "x", "Começar um arquivo novo", "Sair")
    assert seen == ["Cancelar", "Sair"]


# -- importação -------------------------------------------------------------------
@pytest.fixture
def env_files(services, tmp_path):
    services.env_files = (tmp_path / "dados.env", tmp_path / "programa.env")
    return services.env_files


def test_import_shows_names_and_keeps_the_file(card, services, env_files, monkeypatch):
    text = (
        f"\ufeffDEEPSEEK_API_KEY={VALUE}$HOME\nGOOGLE_API_KEY=gem\nGOOGLE_CLIENT_ID=i\n"
        "GOOGLE_CLIENT_SECRET=s\nOUTRA_COISA=x\nOPENAI_API_KEY=\n"
    )
    env_files[0].write_text(text, "utf-8")
    env_files[1].write_text("DEEPSEEK_API_KEY=menor\nopenai_api_key=dois\n", "utf-8")
    services.settings.set_secret("gemini_api_key", "guardada")
    dialogs_seen = []

    def ask(self):
        dialogs_seen.append(self)
        assert VALUE not in shown(self) and "OUTRA_COISA" not in shown(self)
        return self.chosen()

    monkeypatch.setattr(ImportDialog, "ask", ask)
    card.import_env()
    states = [(item.title, box.isChecked()) for box, item in dialogs_seen[0].choices]
    assert states == [
        ("DeepSeek", True),
        ("OpenAI", True),
        ("Google Gemini", False),
        ("Cliente do Google", True),
    ]
    assert services.settings.get_secret("deepseek_api_key") == f"{VALUE}$HOME"
    assert services.settings.get_secret("openai_api_key") == "dois"
    assert services.settings.get_secret("gemini_api_key") == "guardada"
    assert services.settings.get_secret("google_client_secret") == "s"
    assert env_files[0].read_text("utf-8") == text
    assert "apague-o você mesmo" in card.message.text() and VALUE not in shown(card)

    card.import_env()
    box = dialogs_seen[1].choices[2][0]
    assert box.isEnabled() and not dialogs_seen[1].choices[0][0].isEnabled()
    assert not dialogs_seen[1].accept_button.isEnabled()
    box.setChecked(True)
    assert dialogs_seen[1].chosen() == {"gemini_api_key": "gem"}


@pytest.mark.parametrize("content", [None, "", "NADA=1\n", "OPENAI_API_KEY=\n"])
def test_import_without_known_names(card, services, env_files, monkeypatch, content):
    monkeypatch.setattr(ImportDialog, "ask", lambda self: pytest.fail("perguntou"))
    if content is not None:
        env_files[0].write_text(content, "utf-8")
    card.import_env()
    assert "Nenhuma chave conhecida" in card.message.text() and not services.credentials.items()


def test_import_reports_what_was_refused_without_the_value(env_files):
    env_files[0].write_text(f'OPENAI_API_KEY="{VALUE}\nfim"\n', "utf-8")
    env_files[1].write_bytes(b"\xff\xfe\xfd")
    found, refused = read_env(env_files)
    assert found == [] and len(refused) == 2
    assert "OPENAI_API_KEY" in refused[0] and VALUE not in "".join(refused)


def test_found_does_not_show_the_value():
    item = credentials_card.Found(("OPENAI_API_KEY",), "OpenAI", {"openai_api_key": VALUE})
    assert VALUE not in repr(item) and VALUE not in f"{item}"


def test_cancelled_import_changes_nothing(card, services, env_files, monkeypatch):
    env_files[0].write_text(f"OPENAI_API_KEY={VALUE}\n", "utf-8")
    monkeypatch.setattr(ImportDialog, "exec", lambda self: 0)
    card.import_env()
    assert card.message.text() == "Nada foi importado." and not services.credentials.items()


def test_env_files_are_the_two_of_the_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(context, "install_dir", lambda: tmp_path / "programa")
    monkeypatch.setattr("featherbox.core.env.install_dir", lambda: tmp_path / "programa")
    services = create_services(tmp_path / "d", protector=FakeProtector())
    assert services.env_files == (tmp_path / "d" / ".env", tmp_path / "programa" / ".env")
    services.shutdown()
