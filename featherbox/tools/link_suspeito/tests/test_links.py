"""Endereços fictícios, ou páginas públicas conhecidas usadas só como texto. Nada é aberto."""

import unicodedata

import pytest

from ..findings import Finding, drop_hidden, has_bidi, merge, unlink, visible


@pytest.mark.parametrize(
    "char", ["\x1b", "\x00", "\n", "\x9b", "\u200b", "\u202e", "\u2066", "\ufeff", "\u3164", "\xa0"]
)
def test_what_does_not_show_becomes_a_mark(char):
    shown = visible(f"a{char}b")
    assert shown == f"a[U+{ord(char):04X}]b"
    assert has_bidi(char) == (char in "\u202e\u2066")


def test_visible_keeps_portuguese_and_lone_surrogates_do_not_break():
    assert visible("Ação à vista: açúcar, itaú") == "Ação à vista: açúcar, itaú"
    assert visible("\udcff") == "[U+DCFF]"
    decomposed = unicodedata.normalize("NFD", "ação")
    assert visible(decomposed) == decomposed


def test_visible_limits_stacked_accents_and_size():
    assert visible("a" + "\u0301" * 4) == "a\u0301\u0301[U+0301][U+0301]"
    assert visible("x" * 200) == "x" * 200
    assert visible("x" * 10_000_000) == "x" * 199 + "…"
    assert len(visible("\u202e" * 1000, 50)) <= 50


def test_drop_hidden_and_unlink():
    assert drop_hidden("ita\u200bu\u00ad.com") == "itau.com"
    assert unlink("HTTPS://a.com e http:\\\\b.com") == "hxxpS://a.com e hxxp:\\\\b.com"


def test_repetition_does_not_raise_the_level():
    http = [Finding("http", 1, "t", "e", f"site{i}") for i in range(30)]
    result = merge([*http, Finding("ip", 2, "t", "e", "1.2.3.4")])
    assert [(item.code, item.level) for item in result] == [("ip", 2), ("http", 1)]
    assert result[1].evidence == "site0 (e mais 29 ocorrências)"
