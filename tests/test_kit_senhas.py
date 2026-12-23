"""Kit: gerador de senhas e regra de senha nova."""

from __future__ import annotations

import string

import pytest

from featherbox_kit import passwords
from featherbox_kit.passwords import PasswordError, check_new, generate


def test_default_password_has_twenty_characters_of_every_kind():
    for _ in range(50):
        password = generate()
        assert len(password) == 20
        for group in (
            string.ascii_lowercase,
            string.ascii_uppercase,
            string.digits,
            string.punctuation,
        ):
            assert set(password) & set(group)


def test_shortest_password_still_has_every_kind():
    for _ in range(200):
        password = generate(8)
        assert any(c.islower() for c in password)
        assert any(c.isupper() for c in password)
        assert any(c.isdigit() for c in password)
        assert any(c in string.punctuation for c in password)


@pytest.mark.parametrize(
    ("kind", "allowed"),
    [
        ("lower", string.ascii_lowercase),
        ("upper", string.ascii_uppercase),
        ("digits", string.digits),
        ("symbols", string.punctuation),
    ],
)
def test_only_the_chosen_kind(kind, allowed):
    chosen = {name: name == kind for name in ("lower", "upper", "digits", "symbols")}
    assert set(generate(128, **chosen)) <= set(allowed)


def test_passwords_do_not_repeat():
    assert len({generate() for _ in range(200)}) == 200


def test_ambiguous_characters_can_be_avoided():
    drawn = "".join(generate(128, avoid_ambiguous=True) for _ in range(50))
    assert not set(drawn) & set("0Oo1lI|")


@pytest.mark.parametrize("length", [-1, 0, 7, 129])
def test_length_out_of_range_is_refused(length):
    with pytest.raises(PasswordError, match="entre 8 e 128"):
        generate(length)


@pytest.mark.parametrize("length", [8, 128])
def test_length_limits_are_accepted(length):
    assert len(generate(length)) == length


def test_without_any_kind_is_refused():
    with pytest.raises(PasswordError, match="ao menos um"):
        generate(lower=False, upper=False, digits=False, symbols=False)


def test_draw_uses_the_secure_source(monkeypatch):
    calls = []
    original = passwords.secrets.choice
    monkeypatch.setattr(
        passwords.secrets, "choice", lambda chars: calls.append(1) or original(chars)
    )
    generate(16)
    assert len(calls) >= 16


@pytest.mark.parametrize(
    "password",
    [
        "doze letras.",
        "coração de açaí às três",
        "  espaços nas pontas  ",
        "senha com emoji 🔐",
    ],
)
def test_new_password_is_accepted(password):
    check_new(password, password)


@pytest.mark.parametrize(
    ("password", "confirmation", "message"),
    [
        ("", "", "pelo menos 12"),
        ("onze letras", "onze letras", "pelo menos 12"),
        (" " * 12, " " * 12, "só espaços"),
        ("\u00a0\u2003" * 6, "\u00a0\u2003" * 6, "só espaços"),
        ("segredo\tcom tab", "segredo\tcom tab", "controle"),
        ("segredo com nulo\0", "segredo com nulo\0", "controle"),
        ("segredo comprido", "segredo compridO", "diferentes"),
        ("segredo comprido", "segredo comprido ", "diferentes"),
    ],
)
def test_new_password_is_refused_without_being_shown(password, confirmation, message):
    with pytest.raises(PasswordError, match=message) as caught:
        check_new(password, confirmation)
    for secret in filter(str.strip, (password, confirmation)):
        assert secret not in str(caught.value)
        assert secret not in repr(caught.value)
