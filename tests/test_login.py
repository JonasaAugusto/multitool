"""Senha de entrada do app (featherbox.core.login)."""

import pytest

from featherbox.core.login import Login, LoginError, new_recovery_code


@pytest.fixture
def login(services):
    return Login(services.settings, services.cipher)


def test_it_starts_pending_without_a_choice(login):
    assert login.pending
    assert not login.enabled


def test_skip_leaves_the_app_without_a_password(login):
    login.skip()
    assert not login.pending
    assert not login.enabled


def test_a_created_password_is_asked_and_checked(login):
    code = new_recovery_code()
    login.create("segredo-forte", code)
    assert login.enabled and not login.pending
    assert login.check("segredo-forte")
    assert not login.check("outra")
    assert not login.check("")


def test_the_recovery_code_is_accepted_ignoring_case_and_dashes(login):
    code = new_recovery_code()
    login.create("segredo-forte", code)
    assert login.check_code(code.lower())
    assert login.check_code(code.replace("-", " ").lower())
    assert not login.check_code("ERRAD-OERRA-DOERR-ADOER")
    assert not login.check_code("")


def test_a_short_password_is_refused(login):
    with pytest.raises(LoginError):
        login.create("curta", new_recovery_code())


def test_removing_the_password_also_unlocks(login):
    login.create("segredo-forte", new_recovery_code())
    login.skip()
    assert not login.enabled and not login.pending
    assert not login.check("segredo-forte")


def test_each_password_persists_across_instances(services):
    code = new_recovery_code()
    Login(services.settings, services.cipher).create("segredo-forte", code)
    other = Login(services.settings, services.cipher)
    assert other.enabled and other.check("segredo-forte")


def test_a_damaged_record_never_opens_the_app(login, services):
    login.create("segredo-forte", new_recovery_code())
    services.settings.set_state("login.senha", "lixo-que-nao-decifra")
    assert login.enabled  # ainda pede senha
    assert not login.check("segredo-forte")
    assert not login.check_code(new_recovery_code())


def test_the_recovery_code_has_no_ambiguous_letters():
    code = new_recovery_code()
    assert len(code) == 4 * 5 + 3
    assert not set(code) & set("01OILU")
