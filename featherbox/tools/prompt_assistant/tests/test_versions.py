import pytest

from featherbox_kit import textdiff

from .. import versions
from ..versions import AI, EDITED, MAX_VERSIONS, History, Version


def test_each_version_keeps_its_request_and_number():
    history = History()
    first = history.add("Revise.", "revisar", AI)
    second = history.add("Revise bem.", "", EDITED)
    assert [first.number, second.number] == [1, 2] and history.items == (first, second)
    assert history.get(1) == Version(1, "Revise.", "revisar", AI) and history.dropped == 0
    with pytest.raises(KeyError):
        history.get(3)


def test_oldest_leaves_when_full_and_numbers_are_not_reused():
    history = History()
    for number in range(1, MAX_VERSIONS + 2):
        history.add(f"texto {number}", "", AI)
    assert len(history.items) == MAX_VERSIONS and history.dropped == 1
    assert history.items[0].number == 2 and history.items[-1].number == MAX_VERSIONS + 1


def test_the_version_in_use_is_not_the_one_dropped():
    history = History()
    for number in range(MAX_VERSIONS):
        history.add(f"texto {number}", "", AI)
    history.add("editado", "", EDITED, keep=1)
    assert history.get(1).prompt == "texto 0" and history.dropped == 1
    with pytest.raises(KeyError):
        history.get(2)


def _pair(old, new):
    return Version(1, old, "", AI), Version(2, new, "", AI)


def test_comparison_rebuilds_both_texts():
    old, new = _pair("Revise o texto.\nUse [tom].\nFim 🙂", "Revise o código.\nFim 🙂\nObrigado")
    edits = versions.compare(old, new)
    before, after = versions.marked(old.prompt, edits)
    assert "".join(text for text, _ in before) == old.prompt
    assert "".join(text for text, _ in after) == new.prompt
    assert textdiff.apply(old.prompt, edits) == new.prompt
    assert any(changed and "[tom]" in text for text, changed in before)
    assert not any(changed and "Revise" in text for text, changed in before + after)


def test_description_says_what_left_and_what_came_without_judging():
    old, new = _pair("Um.\nUse dois exemplos.", "Um.\nUse três exemplos.")
    text = versions.describe(old.prompt, versions.compare(old, new))
    assert "Linha 2: retirado “dois”; incluído “três”" in text
    assert "retirados: 1" in text and "não diz qual versão funciona melhor" in text


def test_space_only_change_is_named():
    old, new = _pair("a b", "a  b")
    assert "só espaço" in versions.describe(old.prompt, versions.compare(old, new))


def test_equal_versions():
    old, new = _pair("igual", "igual")
    assert versions.describe(old.prompt, versions.compare(old, new)).startswith("Nenhuma")


def test_text_above_the_limit_is_refused():
    with pytest.raises(textdiff.TextTooLargeError, match="grande demais"):
        versions.compare(*_pair("a", "x" * (textdiff.MAX_CHARS + 1)))
