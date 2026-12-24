import pytest

from featherbox_kit.data import JsonData, MemoryData

from .. import journal


@pytest.mark.parametrize("value", [None, 1, "x", [], {}, {"estado": "em andamento"}])
def test_strange_values_do_not_break_the_journal(value):
    data = MemoryData()
    data.put("lotes", "0123456789ab", value)
    data.put("lotes", "nome estranho", {"estado": journal.RUNNING, "arquivos": []})
    book = journal.Journal(data)
    assert book.batches() == [] and "estragado" in book.warning()
    book.clear()
    assert data.items("lotes") == [] and book.warning() == ""


def test_the_last_twenty_batches_are_kept(folder, tmp_path):
    data = JsonData(tmp_path / "h.json")
    book = journal.Journal(data)
    pending = journal.new_batch([journal.Entry(folder, "p", "", "q", 1, 1, 1, 1)])
    ids = []
    for number in range(25):
        batch = journal.new_batch([journal.Entry(folder, f"{number}", "", "n", 1, 1, 1, 1)])
        book.begin(batch)
        book.mark(batch, journal.DONE)
        ids.append(batch.id)
    assert [batch.id for batch in book.batches()] == ids[-20:]
    book.begin(pending)
    assert len(book.batches()) == 20 and book.last().id == ids[-1]
    book.clear()
    assert [batch.id for batch in book.batches()] == [pending.id]
    assert '"p"' in (tmp_path / "h.json").read_text("utf-8")


def test_a_second_batch_waits_for_the_first(folder, book):
    first, second = (
        journal.new_batch([journal.Entry(folder, "a.txt", "", "b.txt", 1, 1, 1, 1)])
        for _ in range(2)
    )
    book.begin(first)
    with pytest.raises(journal.RenameError, match="não terminou"):
        book.begin(second)
    assert book.pending() == first and len(book.batches()) == 1
    book.forget(first)
    assert book.batches() == []


def test_temporary_names_tell_the_batch_and_keep_a_short_extension(folder):
    batch = journal.new_batch(
        journal.Entry(folder, old, "", "n", 1, 1, 1, 1)
        for old in ("a.tar.gz", "b", "c." + "x" * 200)
    )
    assert [entry.temporary for entry in batch.entries] == [
        f"~renomeando-{batch.id}-1.tar.gz",
        f"~renomeando-{batch.id}-2",
        f"~renomeando-{batch.id}-3",
    ]
