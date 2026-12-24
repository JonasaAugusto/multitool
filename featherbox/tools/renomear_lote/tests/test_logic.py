import asyncio

import pytest

from .. import logic
from .test_apply import born, write
from .test_suggest import FakeAI, renamed


def test_from_the_suggestion_to_the_undo(folder, book):
    write(folder, "a.txt", "b.txt")
    items, warnings = logic.collect([folder])
    request = logic.prepare(items, "ponha novo antes")
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    found = asyncio.run(logic.suggest(ai, None, request))
    preview = logic.review(items, found.names, found.notes)
    assert not warnings and preview.ready
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert logic.rename(preview, book).complete
    assert born(folder) == {"novo a.txt": "a.txt", "novo b.txt": "b.txt"}
    assert logic.undo(book.last(), book).undone
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_an_old_preview_is_refused(folder, book):
    write(folder, "a.txt")
    items, _ = logic.collect([folder])
    preview = logic.review(items, logic.apply_rules(items, logic.Rules(prefix="n ")), {})
    (folder / "a.txt").write_text("outro conteúdo", encoding="utf-8")
    with pytest.raises(logic.RenameError, match="Nada foi renomeado"):
        logic.rename(preview, book)
    assert [path.name for path in folder.iterdir()] == ["a.txt"]
