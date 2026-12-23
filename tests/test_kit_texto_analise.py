"""Divisão em blocos, diff e detector de segredos. Os segredos daqui são fictícios."""

from __future__ import annotations

import random
import time

import pytest

from featherbox_kit.chunks import split_text
from featherbox_kit.textdiff import Edit, apply, diff

ADVERSE_SIZE = 200_000


def adverse(piece: str) -> str:
    return (piece * (ADVERSE_SIZE // len(piece) + 1))[:ADVERSE_SIZE]


# -- blocos --------------------------------------------------------------------
CODE = "```python\ndef f():\n\n    return 1. \n```\n"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "x" * 500,
        "👩‍👩‍👧 olá 👍🏽 e\u0301" * 20,
        "linha\r\n\r\noutra. Frase!\r\n" * 20,
        "antes\n\n" + CODE * 6 + "\n\ndepois",
        "~~~\nsem fim\n\n" * 9,
        "\n" * 50 + " \t" * 50 + "\r\r",
    ],
)
@pytest.mark.parametrize("limit", [1, 2, 7, 45, 100, 10_000])
def test_split_keeps_every_character(text, limit):
    chunks = split_text(text, limit)
    assert "".join(chunks) == text
    assert all(0 < len(chunk) <= limit for chunk in chunks)


def test_split_keeps_every_character_of_random_texts():
    rng = random.Random(5)
    pieces = ["a", "é", "🎉", " ", ". ", "\n", "\n\n", "\r\n", "```\n", "~~~~", "\u200d", "palavra"]
    for _ in range(300):
        text = "".join(rng.choices(pieces, k=rng.randrange(60)))
        limit = rng.randrange(1, 40)
        chunks = split_text(text, limit)
        assert "".join(chunks) == text
        assert all(0 < len(chunk) <= limit for chunk in chunks)


@pytest.mark.parametrize(
    "text,limit,expected",
    [
        ("um\ndois\n\ntrês\nquatro", 14, ["um\ndois\n\n", "três\nquatro"]),
        ("um dois. três\nquatro cinco", 20, ["um dois. três\n", "quatro cinco"]),
        ("Um dois. Três quatro", 15, ["Um dois. ", "Três quatro"]),
        ("um dois três", 9, ["um dois ", "três"]),
        ("abcdef", 4, ["abcd", "ef"]),
        ("cabe", 4, ["cabe"]),
    ],
)
def test_split_prefers_the_best_boundary(text, limit, expected):
    assert split_text(text, limit) == expected


def test_code_block_that_fits_is_never_split():
    text = "Explicação curta.\n" + CODE + "Fim. " * 10
    for limit in range(len(CODE), len(text)):
        assert any(CODE in chunk for chunk in split_text(text, limit)), limit


def test_code_block_larger_than_the_limit_is_split_by_line():
    code = "```\n" + "linha de código\n" * 10 + "```\n"
    chunks = split_text(code, 40)
    assert "".join(chunks) == code and all(chunk.endswith("\n") for chunk in chunks)


def test_hard_cut_keeps_emoji_and_crlf_together():
    family = "👩‍👩‍👧"
    assert split_text("abc" + family, 6) == ["abc", family]
    assert split_text("abc\r\n", 4) == ["abc", "\r\n"]


def test_split_rejects_invalid_limit():
    with pytest.raises(ValueError):
        split_text("x", 0)


@pytest.mark.parametrize("piece", ["x", ".", " ", "\n", "`", "```\n", "a\u0301", "\u200d", '."'])
def test_split_is_fast_with_adverse_text(piece):
    text = adverse(piece)
    begin = time.perf_counter()
    assert "".join(split_text(text, 1000)) == text
    assert time.perf_counter() - begin < 1


# -- diff ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "before,after",
    [
        ("", ""),
        ("", "novo\n"),
        ("antigo\n", ""),
        ("Nos vamos a reunião.\r\n", "Nós vamos à reunião.\n"),
        ("a\n\nb 🎉 c\n", "a\nb 👍🏽 c d"),
        ("cafe\u0301 _x_ \ud800", "café _y_"),
        ("um dois três", "quatro cinco\nseis"),
    ],
)
def test_diff_goes_both_ways(before, after):
    edits = diff(before, after)
    assert apply(before, edits) == after and apply(before, []) == before
    assert all(before[e.start : e.end] == e.before != e.after for e in edits)


def test_diff_goes_both_ways_with_random_texts():
    rng = random.Random(7)
    pieces = ["a", "b", "casa", " ", " ", "\n", "\r\n", ".", "1,5", "🎉", "\u2028"]
    for _ in range(300):
        before, after = ("".join(rng.choices(pieces, k=rng.randrange(40))) for _ in range(2))
        edits = diff(before, after)
        assert apply(before, edits) == after and apply(before, []) == before
        # Qualquer subconjunto é aplicável, em qualquer ordem.
        some = [edit for edit in edits if rng.random() < 0.5]
        assert apply(before, some[::-1]) == apply(before, some)


def test_diff_by_word_and_by_line():
    before = "igual\nNos pagamos 1.250,00 reais\nsai\n"
    after = "igual\nNós pagamos 1.350,00 reais\nsai\nentra\n"
    assert diff(before, after) == [
        Edit("replace", "Nos", "Nós", 6, 9),
        Edit("replace", "1.250,00", "1.350,00", 18, 26),
        Edit("insert", "", "entra\n", 37, 37),
    ]


def test_apply_only_the_accepted_edits():
    before = "Nos vamos a praia"
    first, second = diff(before, "Nós vamos à praia")
    assert apply(before, [first]) == "Nós vamos a praia"
    assert apply(before, [second]) == "Nos vamos à praia"


def test_apply_refuses_edits_from_another_text():
    edits = diff("um dois", "um três")
    with pytest.raises(ValueError, match="não correspondem"):
        apply("outro texto", edits)
    with pytest.raises(ValueError, match="não correspondem"):
        apply("um dois", edits * 2)


def test_huge_line_is_compared_whole():
    before = "a " * 11_000
    (edit,) = diff(before, before + "b")
    assert (edit.before, edit.after) == (before, before + "b")


def test_diff_of_long_texts_is_fast():
    words = [f"palavra{n % 997}" for n in range(9_000)]
    before, after = " ".join(words[:4_500]), " ".join(words[4_400:8_900])
    begin = time.perf_counter()
    assert apply(before, diff(before, after)) == after
    assert time.perf_counter() - begin < 5
