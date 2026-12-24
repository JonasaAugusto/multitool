"""Mudanças do usuário na ata."""

from .. import edits, verify
from ..edits import Edit
from .test_export import RAWS, build


def items():
    return build(RAWS)[0].items


def test_change_keeps_the_proof_and_says_who_changed():
    task = items()[1]
    changed = edits.apply(task, Edit("  Outro\ntexto ", "", "dia 3"))
    assert changed.text == "Outro texto" and changed.owner == "não identificado"
    assert changed.proof == task.proof and changed.due == "dia 3"
    assert changed.warnings[0] == edits.EDITED and edits.is_edited(changed)
    assert not edits.is_edited(task)


def test_change_back_is_no_change():
    for item in items():
        assert edits.apply(item, edits.edit_of(item)) is item
        assert edits.apply(item, None) is item


def test_blank_text_keeps_the_original():
    task = items()[1]
    assert edits.apply(task, Edit("  ", "Marta")).text == task.text


def test_old_warnings_are_said_to_be_about_the_first_text():
    unproven = items()[2]
    changed = edits.apply(unproven, Edit("Outro", "Bia"))
    assert "sobre o texto da IA" in changed.warnings[0]
    assert changed.warnings[1:] == unproven.warnings and not changed.proven


def test_removed_items_leave_and_repeated_ones_have_their_own_key():
    first, *rest = items()
    pairs = edits.keyed([first, first, *rest])
    assert len({key for key, _ in pairs}) == 4
    left = edits.kept([first, first, *rest], {pairs[1][0]: Edit("", removed=True)})
    assert left == (first, *rest)


def test_change_to_an_item_that_no_longer_exists_is_reported():
    changes = {"sumiu": Edit("Meu texto"), "excluido": Edit("Outro", removed=True)}
    assert edits.lost(items(), changes) == ("Meu texto",)
    assert edits.kept(items(), changes) == items()


def test_keys_do_not_depend_on_what_is_checked_again():
    assert [key for key, _ in edits.keyed(items())] == [key for key, _ in edits.keyed(items())]
    assert verify.TASK == items()[1].kind
