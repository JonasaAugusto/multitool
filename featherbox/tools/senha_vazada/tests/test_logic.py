"""Nenhum teste usa a internet. As senhas são fictícias ou públicas."""

import pytest

from .. import logic

PASSWORD = "password"
PREFIX = "5BAA6"
SUFFIX = "1E4C9B93F3F0682250B6CF8331B7EE68FD8"
OTHER = "0" * 34 + "A"


def test_hash_is_split_in_prefix_and_rest():
    assert logic.split_hash(PASSWORD) == (PREFIX, SUFFIX)


def test_password_is_hashed_exactly_as_typed():
    variants = ("senha", " senha", "senha ", "Senha", "\u00e9", "e\u0301")
    assert len({logic.split_hash(text) for text in variants}) == len(variants)


@pytest.mark.parametrize("password", ["", "ficticia\ud800"])
def test_unusable_password_is_refused_without_repeating_it(password):
    with pytest.raises(logic.InputError) as caught:
        logic.split_hash(password)
    assert "ficticia" not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (f"{OTHER}:9\r\n{SUFFIX}:3", 3),
        (f"{SUFFIX.lower()}:3\n", 3),
        (f"{SUFFIX}:0\r\n{OTHER}:9", 0),
        (f"{OTHER}:9\r\n", 0),
    ],
)
def test_count_in(body, count):
    assert logic.count_in(body.encode(), SUFFIX) == count


@pytest.mark.parametrize(
    "body",
    [
        "",
        "\n",
        "<html>Entre na rede</html>",
        f"{OTHER}:9\r\n\r\n{OTHER}:9",
        f"{OTHER}:",
        f"{OTHER}:-1",
        f"{OTHER}:1,5",
        f"{OTHER[1:]}:1",
        f"{OTHER}:9\r\nerro",
        f"{SUFFIX}:3\r\nerro",
        f"\ufeff{OTHER}:9",
    ],
)
def test_strange_answer_is_an_error_not_an_absence(body):
    with pytest.raises(logic.ResponseError):
        logic.count_in(body.encode(), SUFFIX)
