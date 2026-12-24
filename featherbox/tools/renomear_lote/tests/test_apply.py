import errno
import hashlib
import os
import sys
import threading
from collections import Counter

import pytest

from featherbox_kit import data as kit_data
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError

from .. import apply, journal, moves, plan

windows = pytest.mark.skipif(sys.platform != "win32", reason="só existe no Windows")


def write(folder, *found):
    """Arquivos fictícios; o conteúdo diz com que nome cada um nasceu."""
    for name in found:
        (folder / name).write_text(f"nasci {name}", encoding="utf-8")


def preview(folder, changes):
    items, _ = plan.collect([folder])
    built = plan.build(
        items, {folder / old: new for old, new in changes.items()}, allow_extension=True
    )
    assert built.ready, built.rows
    return built


def born(folder):
    """Nome atual → nome de nascença, pelo conteúdo."""
    return {
        path.name: path.read_text(encoding="utf-8").removeprefix("nasci ")
        for path in folder.iterdir()
    }


def hashes(folder):
    return Counter(hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir())


def before_step(monkeypatch, number, action):
    """Executa ``action(origem, destino)`` antes da troca de nome de número ``number``."""
    real, count = moves.move, 0

    def move(source, destination, matches):
        nonlocal count
        count += 1
        if count == number:
            action(source, destination)
        real(source, destination, matches)

    monkeypatch.setattr(moves, "move", move)


SIX = {f"{letter}.txt": f"novo {letter}.txt" for letter in "abcdef"}


@pytest.mark.parametrize(
    "changes",
    [
        {"a.txt": "b.txt", "b.txt": "a.txt"},
        {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "a.txt"},
        {"a.txt": "b.txt", "b.txt": "c.txt"},
        {"foto.JPG": "Foto.jpg"},
        {"a.txt": "A.TXT", "b.txt": "ação 😀.txt"},
        {"a.tar.gz": "b.tar.gz", "sem": "com.txt", "x." + "y" * 250: "z"},
    ],
)
def test_every_file_gets_its_name_and_keeps_its_content(folder, book, changes):
    write(folder, *changes, "outro.txt")
    before = hashes(folder)
    done = apply.rename(preview(folder, changes), book)
    assert born(folder) == {new: old for old, new in changes.items()} | {"outro.txt": "outro.txt"}
    assert hashes(folder) == before
    assert (done.renamed, done.undone, done.complete, done.failed) == (
        len(changes),
        False,
        True,
        (),
    )
    assert book.pending() is None and book.last().state == journal.DONE


def test_the_message_counts_the_files(folder, book):
    write(folder, "a.txt", "b.txt")
    assert apply.rename(preview(folder, {"a.txt": "c.txt"}), book).message == "1 arquivo renomeado."
    done = apply.rename(preview(folder, {"b.txt": "d.txt", "c.txt": "e.txt"}), book)
    assert done.message == "2 arquivos renomeados."


def test_several_folders_in_one_batch(folder, book):
    for name in ("x", "y"):
        (folder / name).mkdir()
        write(folder / name, "a.txt")
    items, _ = plan.collect([folder], recursive=True)
    built = plan.build(items, {item.path: "b.txt" for item in items})
    assert apply.rename(built, book).renamed == 2
    assert born(folder / "x") == born(folder / "y") == {"b.txt": "a.txt"}


def test_identifier_date_and_read_only_survive(folder, book):
    write(folder, "a.txt")
    os.chmod(folder / "a.txt", 0o444)
    before = os.stat(folder / "a.txt")
    apply.rename(preview(folder, {"a.txt": "b.txt"}), book)
    after = os.stat(folder / "b.txt")
    os.chmod(folder / "b.txt", 0o666)
    assert (after.st_ino, after.st_mtime_ns, after.st_mode) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_mode,
    )


def test_the_journal_is_on_disk_before_the_first_change(folder, book, tmp_path, monkeypatch):
    write(folder, "a.txt", "b.txt")
    seen = []

    def look(source, destination):
        # Outro programa, lendo do disco, já encontra o lote inteiro.
        batch = journal.Journal(JsonData(tmp_path / "diário" / "histórico.json")).pending()
        seen.append([(entry.old, entry.new) for entry in batch.entries])

    before_step(monkeypatch, 1, look)
    apply.rename(preview(folder, {"a.txt": "b.txt", "b.txt": "a.txt"}), book)
    assert seen == [[("a.txt", "b.txt"), ("b.txt", "a.txt")]]


@windows
def test_a_file_in_use_stops_everything_before_it_starts(folder, book):
    write(folder, *SIX)
    built = preview(folder, SIX)
    with open(folder / "d.txt", encoding="utf-8"):
        with pytest.raises(journal.RenameError, match='Em uso por outro programa: "d.txt"'):
            apply.rename(built, book)
    assert born(folder) == {name: name for name in SIX}
    assert book.batches() == []


@windows
@pytest.mark.parametrize("step", range(1, 13))
def test_no_program_can_hold_a_file_in_the_middle(folder, book, monkeypatch, step):
    """Preso com o nome provisório, ele não poderia seguir nem voltar."""
    write(folder, *SIX)
    built = preview(folder, SIX)

    def hold(source, _):
        with pytest.raises(PermissionError):
            open(source, "rb")

    before_step(monkeypatch, step, hold)
    assert apply.rename(built, book).complete
    assert born(folder) == {new: old for old, new in SIX.items()}
    with open(folder / "novo a.txt", encoding="utf-8"):
        pass  # solto ao terminar


@windows
def test_a_file_that_becomes_in_use_after_the_check_changes_nothing(folder, book, monkeypatch):
    write(folder, *SIX)
    built = preview(folder, SIX)
    real, opened = book.begin, []

    def begin(batch):
        real(batch)
        opened.append(open(folder / "d.txt", "rb"))

    monkeypatch.setattr(book, "begin", begin)
    try:
        done = apply.rename(built, book)
    finally:
        opened[0].close()
    assert "em uso" in done.message and done.message.endswith("Nenhum nome mudou.")
    assert (done.renamed, done.undone, done.complete) == (0, True, False)
    assert born(folder) == {name: name for name in SIX}
    assert book.batches() == []


def _edit(path):
    path.write_text("editado agora", encoding="utf-8")


def _replace(path):
    other = path.with_name("outro")
    other.write_text("de outro programa", encoding="utf-8")
    os.replace(other, path)


@pytest.mark.parametrize("change", [_edit, _replace, os.unlink])
def test_a_file_changed_after_the_preview_asks_for_another(folder, book, change):
    write(folder, "a.txt", "b.txt")
    built = preview(folder, {"a.txt": "c.txt", "b.txt": "d.txt"})
    change(folder / "b.txt")
    before = hashes(folder)
    with pytest.raises(journal.RenameError, match="faça a prévia de novo"):
        apply.rename(built, book)
    assert "a.txt" in os.listdir(folder) and hashes(folder) == before
    assert book.batches() == []


def test_a_name_taken_after_the_preview_asks_for_another(folder, book):
    write(folder, "a.txt")
    built = preview(folder, {"a.txt": "c.txt"})
    write(folder, "C.txt")
    with pytest.raises(journal.RenameError, match="A pasta mudou"):
        apply.rename(built, book)
    assert born(folder) == {"a.txt": "a.txt", "C.txt": "C.txt"}


@pytest.mark.parametrize("step", range(1, 9))
def test_a_destination_created_in_the_middle_is_never_replaced(folder, book, monkeypatch, step):
    changes = {name: SIX[name] for name in ("a.txt", "b.txt", "c.txt", "d.txt")}
    write(folder, *changes)
    before = hashes(folder)
    created = []

    def create(_, destination):
        created.append(destination)
        destination.write_text("de outro programa", encoding="utf-8")

    built = preview(folder, changes)
    before_step(monkeypatch, step, create)
    done = apply.rename(built, book)
    assert done.undone and "Outro programa criou" in done.message
    assert created[0].read_text("utf-8") == "de outro programa"
    created[0].unlink()
    assert born(folder) == {name: name for name in changes} and hashes(folder) == before


def test_a_file_swapped_in_the_middle_is_not_touched(folder, book, monkeypatch):
    write(folder, "a.txt", "b.txt")
    built = preview(folder, {"a.txt": "c.txt", "b.txt": "d.txt"})

    def swap(source, _):
        os.rename(source, folder / "guardado.txt")
        source.write_text("de outro programa", encoding="utf-8")

    before_step(monkeypatch, 2, swap)
    done = apply.rename(built, book)
    assert "Outro programa trocou o arquivo" in done.message
    assert born(folder) == {
        "a.txt": "a.txt",
        "b.txt": "de outro programa",
        "guardado.txt": "b.txt",
    }
    assert done.failed == (("b.txt", "não encontrado na pasta"),)
    assert book.pending(), "o arquivo saiu do lugar, e o usuário precisa saber"


def test_when_the_way_back_also_fails_the_batch_stays_pending(folder, book, monkeypatch):
    changes = {"a.txt": "x.txt", "b.txt": "y.txt", "c.txt": "z.txt"}
    write(folder, *changes)
    before = hashes(folder)
    built = preview(folder, changes)
    real = moves.move

    def move(source, destination, matches):
        # c não chega ao nome final, e b não volta do provisório.
        if destination.name in ("z.txt", "b.txt"):
            raise OSError(errno.EIO, "falha do disco")
        real(source, destination, matches)

    monkeypatch.setattr(moves, "move", move)
    done = apply.rename(built, book)
    assert not done.undone and "continua pendente" in done.message
    batch = book.pending()
    temporary = batch.entries[1].temporary
    assert done.failed == (("b.txt", f'está como "{temporary}"'),)
    assert born(folder) == {"a.txt": "a.txt", temporary: "b.txt", "c.txt": "c.txt"}

    monkeypatch.setattr(moves, "move", real)
    assert apply.undo(batch, book).complete
    assert born(folder) == {name: name for name in changes} and hashes(folder) == before


def _full_disk(*_):
    raise OSError(errno.ENOSPC, "sem espaço")


def test_no_room_for_the_journal_changes_nothing(folder, book, monkeypatch):
    write(folder, *SIX)
    built = preview(folder, SIX)
    monkeypatch.setattr(kit_data.os, "fsync", _full_disk)
    with pytest.raises(FileError, match="Não foi possível gravar"):
        apply.rename(built, book)
    assert born(folder) == {name: name for name in SIX}
    assert book.batches() == []


def test_no_room_to_record_the_end_keeps_the_batch_recoverable(folder, book, monkeypatch):
    write(folder, "a.txt")
    built = preview(folder, {"a.txt": "b.txt"})
    with monkeypatch.context() as patch:
        before_step(patch, 2, lambda *_: patch.setattr(kit_data.os, "fsync", _full_disk))
        done = apply.rename(built, book)
    assert done.complete and "O histórico não pôde ser atualizado" in done.message
    assert born(folder) == {"b.txt": "a.txt"}
    assert apply.undo(book.pending(), book).complete
    assert born(folder) == {"a.txt": "a.txt"}


def test_an_unreadable_journal_changes_nothing_and_is_kept(folder, book, tmp_path):
    write(folder, "a.txt")
    built = preview(folder, {"a.txt": "b.txt"})
    file = tmp_path / "diário" / "histórico.json"
    file.parent.mkdir()
    file.write_text('{"lotes": {', encoding="utf-8")
    with pytest.raises(FileError, match="ilegível"):
        apply.rename(built, book)
    assert born(folder) == {"a.txt": "a.txt"}
    assert file.read_text("utf-8") == '{"lotes": {'


@pytest.mark.parametrize("steps", range(13))
def test_cancelling_brings_all_names_back(folder, book, steps):
    write(folder, *SIX)
    cancel, fractions = threading.Event(), []
    if not steps:
        cancel.set()

    def progress(fraction):
        fractions.append(fraction)
        if len(fractions) == steps:
            cancel.set()

    done = apply.rename(preview(folder, SIX), book, cancel=cancel, on_progress=progress)
    if steps == 12:  # já tinha terminado
        assert done.complete and fractions[-1] == 1.0
        return
    assert (done.message, done.undone) == ("Cancelado. Nenhum nome mudou.", True)
    assert born(folder) == {name: name for name in SIX} and book.batches() == []


@pytest.mark.parametrize("step", range(1, 13))
def test_an_interruption_right_after_a_step_also_brings_names_back(folder, book, monkeypatch, step):
    write(folder, *SIX)
    built = preview(folder, SIX)
    real, count = moves.move, 0

    def move(*args):
        nonlocal count
        real(*args)
        count += 1
        if count == step:
            raise KeyboardInterrupt

    monkeypatch.setattr(moves, "move", move)
    with pytest.raises(KeyboardInterrupt):
        apply.rename(built, book)
    assert born(folder) == {name: name for name in SIX} and book.batches() == []


def test_two_names_of_the_same_file_are_refused(folder, book):
    write(folder, "a.txt")
    os.link(folder / "a.txt", folder / "b.txt")
    built = preview(folder, {"a.txt": "b.txt", "b.txt": "a.txt"})
    with pytest.raises(journal.RenameError, match="mesmo arquivo com dois nomes"):
        apply.rename(built, book)
    assert sorted(os.listdir(folder)) == ["a.txt", "b.txt"]


def test_without_stable_identifiers_size_and_date_are_used(folder, book, monkeypatch):
    monkeypatch.setattr(moves, "stable_ids", lambda path: False)
    write(folder, "a.txt", "bb.txt")
    apply.rename(preview(folder, {"a.txt": "bb.txt", "bb.txt": "a.txt"}), book)
    batch = book.last()
    assert [entry.file_id for entry in batch.entries] == [0, 0]
    assert born(folder) == {"bb.txt": "a.txt", "a.txt": "bb.txt"}
    _edit(folder / "a.txt")
    assert ("bb.txt", "não encontrado na pasta") in apply.undo(batch, book).failed
    assert "bb.txt" in os.listdir(folder)


def test_without_stable_identifiers_twins_are_refused(folder, book, monkeypatch):
    monkeypatch.setattr(moves, "stable_ids", lambda path: False)
    write(folder, "a.txt", "b.txt")
    for name in ("a.txt", "b.txt"):
        os.utime(folder / name, ns=(10**18, 10**18))
    with pytest.raises(journal.RenameError, match="mesmo tamanho e a mesma data"):
        apply.rename(preview(folder, {"a.txt": "b.txt", "b.txt": "a.txt"}), book)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_only_one_batch_runs_at_a_time(folder, book):
    write(folder, "a.txt")
    built = preview(folder, {"a.txt": "b.txt"})
    refused = []

    def another(_):
        def attempt():
            with pytest.raises(journal.RenameError, match="ainda está renomeando") as error:
                apply.undo(book.pending(), book)
            refused.append(error)

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()

    assert apply.rename(built, book, on_progress=another).complete
    assert len(refused) == 2 and born(folder) == {"b.txt": "a.txt"}


def test_a_blocked_or_empty_preview_is_refused(folder):
    write(folder, "a.txt")
    items, _ = plan.collect([folder])
    book = journal.Journal(MemoryData())
    for changes in ({}, {folder / "a.txt": "CON.txt"}):
        with pytest.raises(journal.RenameError):
            apply.rename(plan.build(items, changes), book)
    assert born(folder) == {"a.txt": "a.txt"}
