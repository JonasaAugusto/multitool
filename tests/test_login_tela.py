"""Tela de entrada (featherbox.ui.login) e cartão das Configurações (login_card)."""

import pytest

from featherbox.ui import dialogs
from featherbox.ui.login import LoginPage
from featherbox.ui.login_card import LoginCard


@pytest.fixture
def login(services):
    return services.login


def _catch(signal):
    hits = []
    signal.connect(lambda *a: hits.append(a))
    return hits


# -- tela de entrada ---------------------------------------------------------
def test_first_open_shows_the_choice(qtbot, login):
    page = LoginPage(login)
    qtbot.addWidget(page)
    page.start()
    assert page.steps.currentWidget() is page.choice


def test_using_without_a_password_opens_the_app(qtbot, login):
    page = LoginPage(login)
    qtbot.addWidget(page)
    accepted = _catch(page.accepted)
    page.start()
    page.without_password.click()
    assert accepted and not login.enabled and not login.pending


def test_creating_a_password_shows_a_code_and_then_enters(qtbot, login):
    page = LoginPage(login)
    qtbot.addWidget(page)
    accepted = _catch(page.accepted)
    page.start()
    page.with_password.click()
    page.new_password.setText("curta")
    page.new_again.setText("curta")
    page.create_button.click()
    assert page.steps.currentWidget() is page.creation  # recusada, continua ali
    assert not accepted
    page.new_password.setText("segredo-forte")
    page.new_again.setText("segredo-forte")
    page.create_button.click()
    assert page.steps.currentWidget() is page.code_step
    assert page.code_label.text()  # o código aparece
    assert not login.enabled  # só vale ao confirmar
    page.finish_button.click()
    assert accepted and login.enabled and login.check("segredo-forte")


def test_a_wrong_password_does_not_enter(qtbot, login):
    login.create("segredo-forte", "AAAAA-BBBBB-CCCCC-DDDDD")
    page = LoginPage(login)
    qtbot.addWidget(page)
    accepted = _catch(page.accepted)
    page.start()
    assert page.steps.currentWidget() is page.entry
    page.password.setText("errada")
    page.submit()
    assert not accepted
    page.password.setText("segredo-forte")
    page.submit()
    assert accepted


def test_recovery_with_the_code_leads_to_a_new_password(qtbot, login):
    code = "AAAAA-BBBBB-CCCCC-DDDDD"
    login.create("velha-senha", code)
    page = LoginPage(login)
    qtbot.addWidget(page)
    page.start()
    page.forgot_button.click()
    assert page.steps.currentWidget() is page.recovery
    page.recovery_code.setText("ERRAD-OERRA-DOERR-ADOER")
    page._recover()
    assert page.steps.currentWidget() is page.recovery  # código errado fica
    page.recovery_code.setText(code)
    page._recover()
    assert page.steps.currentWidget() is page.creation


def test_creation_from_settings_can_be_cancelled(qtbot, login):
    page = LoginPage(login)
    qtbot.addWidget(page)
    cancelled = _catch(page.cancelled)
    page.start_creation()
    assert page.steps.currentWidget() is page.creation
    page.back_button.click()
    assert cancelled


# -- cartão das Configurações ------------------------------------------------
def test_card_without_password_offers_to_create(qtbot, login):
    card = LoginCard(login)
    qtbot.addWidget(card)
    requested = _catch(card.creation_requested)
    assert card.remove_button.isHidden()
    card.create_button.click()
    assert requested


def test_card_removes_the_password_after_confirming(qtbot, login, monkeypatch):
    login.create("segredo-forte", "AAAAA-BBBBB-CCCCC-DDDDD")
    card = LoginCard(login)
    qtbot.addWidget(card)
    changed = _catch(card.changed)
    assert not card.remove_button.isHidden()

    monkeypatch.setattr(dialogs, "ask_password", lambda *a, **k: "errada")
    card.remove_password()
    assert login.enabled and not changed  # senha atual errada não tira

    monkeypatch.setattr(dialogs, "ask_password", lambda *a, **k: "segredo-forte")
    card.remove_password()
    assert not login.enabled and changed
