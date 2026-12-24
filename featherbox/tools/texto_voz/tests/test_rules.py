import re

import pytest

from ..rules import Change, Rule, apply, scan


def rule(kind, pattern, after):
    convert = after if callable(after) else lambda match: after
    return Rule(kind, re.compile(pattern), convert)


def test_positions_are_from_the_original_text():
    changes = scan("a 1 b 1", [rule("n", "1", "um")])
    assert changes == [Change(2, 3, "1", "um", "n"), Change(6, 7, "1", "um", "n")]
    assert apply("a 1 b 1", changes) == "a um b um"


def test_first_rule_wins_and_none_passes_to_the_next():
    rules = [rule("a", "xy", lambda match: None), rule("b", "xy", "B"), rule("c", "x", "C")]
    assert [(c.kind, c.before) for c in scan("xy x", rules)] == [("b", "xy"), ("c", "x")]


def test_refused_match_is_tried_again_ahead():
    refuse_first = rule("a", "aa", lambda match: None if match.start() == 0 else "b")
    assert apply("aaa", scan("aaa", [refuse_first])) == "ab"


def test_replaced_text_is_never_read_again():
    assert apply("12", scan("12", [rule("a", "1", "2"), rule("b", "2", "1")])) == "21"


def test_rule_does_not_match_inside_a_replaced_part():
    rules = [rule("long", "abc", "X"), rule("short", "c", "Y")]
    assert apply("abcc", scan("abcc", rules)) == "XY"


def test_lookbehind_sees_the_text_already_replaced():
    rules = [rule("a", "a", "A"), rule("b", "(?<=a)b", "B")]
    assert apply("abb", scan("abb", rules)) == "ABb"


def test_empty_match_and_equal_text_change_nothing():
    assert scan("abc", [rule("empty", "x*", "!"), rule("same", "b", "b")]) == []
    assert scan("", [rule("a", "a", "b")]) == []


@pytest.mark.parametrize(
    "changes",
    [
        [Change(0, 1, "x", "y", "k")],
        [Change(0, 2, "ab", "y", "k"), Change(1, 2, "b", "y", "k")],
    ],
)
def test_apply_refuses_changes_from_another_text(changes):
    with pytest.raises(ValueError):
        apply("abc", changes)
