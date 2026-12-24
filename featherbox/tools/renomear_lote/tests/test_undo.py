import json
import os
import random
import subprocess
import sys
import time

import pytest

from featherbox_kit.data import MemoryData

from .. import apply, journal, moves, plan
from .test_apply import before_step, born, hashes, preview, write

PACKAGE = apply.__name__.rpartition(".")[0]
# Um círculo de três e um nome novo: o caso em que os nomes do lote se cruzam.
FOUR = {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "a.txt", "d.txt": "é novo.txt"}
ORIGINALS = {name: name for name in FOUR}
RENAMED = {new: old for old, new in FOUR.items()}

# Num ambiente virtual, o python.exe é um lançador que abre outro processo: encerrá-lo não espera o
# Python de verdade, que ainda pode segurar um arquivo. Este é o Python direto, sem o lançador.
PYTHON = sys._base_executable

# Um processo de verdade, morto sem aviso no ponto pedido: os._exit não executa nenhum "finally".
CHILD = """
import importlib, json, os, sys, tempfile, time
from pathlib import Path
from featherbox_kit import data

package, folder, file, temporary, work, kind, point, changes = sys.argv[1:]
apply, journal, moves, plan = (
    importlib.import_module(f"{package}.{name}") for name in ("apply", "journal", "moves", "plan")
)
tempfile.tempdir = temporary
folder, point, changes = Path(folder), int(point), json.loads(changes)
book = journal.Journal(data.JsonData(file))
counts = {}

def dying(real, name, after):
    def call(*args):
        counts[name] = counts.get(name, 0) + 1
        if name == kind and counts[name] == point and not after:
            os._exit(9)
        result = real(*args)
        if name == kind and counts[name] == point:
            os._exit(9)
        if kind == "slow" and name == "move":
            print(counts[name], flush=True)
            time.sleep(0.02)
        return result
    return call

moves.move = dying(moves.move, "move", True)
real_replace = os.replace
os.replace = dying(real_replace, "before-journal", False)
os.replace = dying(os.replace, "journal", True)
if work == "rename-and-fail":  # o último passo falha, e a morte vem durante a volta
    real_move = moves.move
    def failing(source, destination, matches):
        if destination.name == list(changes.values())[-1]:
            raise OSError("falha")
        real_move(source, destination, matches)
    moves.move = failing
if work == "undo":
    apply.undo(book.pending() or book.last(), book)
elif work == "finish":
    apply.finish(book.pending(), book)
else:
    items, _ = plan.collect([folder])
    names = {folder / old: new for old, new in changes.items()}
    apply.rename(plan.build(items, names, allow_extension=True), book)
"""


def command(folder, tmp_path, work, kind, point, changes=FOUR):
    (tmp_path / "trava").mkdir(exist_ok=True)
    values = [PACKAGE, folder, tmp_path / "diário" / "histórico.json", tmp_path / "trava"]
    values += [work, kind, point, json.dumps(changes)]
    return [PYTHON, "-X", "utf8", "-c", CHILD, *map(str, values)]


def environment():
    return {**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}


def killed(folder, tmp_path, work, kind, point):
    done = subprocess.run(
        command(folder, tmp_path, work, kind, point),
        env=environment(),
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 9, done.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize("ending", ["undo", "finish"])
@pytest.mark.parametrize(
    ("kind", "point"), [("journal", 1), *(("move", step) for step in range(1, 9))]
)
def test_after_dying_at_any_step_the_batch_can_be_undone_or_finished(
    folder, book, tmp_path, kind, point, ending
):
    write(folder, *FOUR)
    before = hashes(folder)
    killed(folder, tmp_path, "rename", kind, point)
    assert hashes(folder) == before
    batch = book.pending()
    assert [entry.old for entry in batch.entries] == list(FOUR)
    if ending == "undo":
        assert apply.undo(batch, book).complete
        assert born(folder) == ORIGINALS
    else:
        assert apply.finish(batch, book).complete
        assert born(folder) == RENAMED
    assert hashes(folder) == before and book.pending() is None


def test_dying_while_the_journal_is_written_changes_nothing(folder, book, tmp_path):
    write(folder, *FOUR)
    killed(folder, tmp_path, "rename", "before-journal", 1)
    assert born(folder) == ORIGINALS and book.batches() == []


def test_dying_before_recording_the_end(folder, book, tmp_path):
    write(folder, *FOUR)
    killed(folder, tmp_path, "rename", "before-journal", 2)
    assert born(folder) == RENAMED
    assert apply.undo(book.pending(), book).complete
    assert born(folder) == ORIGINALS


def test_dying_after_recording_the_end(folder, book, tmp_path):
    write(folder, *FOUR)
    killed(folder, tmp_path, "rename", "journal", 2)
    assert born(folder) == RENAMED and book.pending() is None
    assert apply.undo(book.last(), book).complete
    assert born(folder) == ORIGINALS


@pytest.mark.parametrize("point", range(9, 16))
def test_dying_during_the_way_back(folder, book, tmp_path, point):
    write(folder, *FOUR)
    before = hashes(folder)
    killed(folder, tmp_path, "rename-and-fail", "move", point)
    assert hashes(folder) == before
    assert apply.undo(book.pending(), book).complete
    assert born(folder) == ORIGINALS


@pytest.mark.parametrize(
    ("kind", "point"),
    [("journal", 1), *(("move", step) for step in range(1, 9)), ("before-journal", 2)],
)
def test_dying_while_undoing_lets_it_be_undone_again(folder, book, tmp_path, kind, point):
    write(folder, *FOUR)
    before = hashes(folder)
    apply.rename(preview(folder, FOUR), book)
    killed(folder, tmp_path, "undo", kind, point)
    assert hashes(folder) == before
    assert apply.undo(book.pending(), book).complete
    assert born(folder) == ORIGINALS and book.pending() is None


@pytest.mark.parametrize("after", [1, 5, 13, 24, 37])
def test_a_process_killed_from_outside(folder, book, tmp_path, after):
    """Morte pedida por outro programa (como no Gerenciador de Tarefas), em instante qualquer."""
    changes = {f"{number}.txt": f"{(number + 1) % 20}.txt" for number in range(20)}
    write(folder, *changes)
    before = hashes(folder)
    child = subprocess.Popen(
        command(folder, tmp_path, "rename", "slow", 0, changes),
        env=environment(),
        stdout=subprocess.PIPE,
    )
    try:
        for _ in range(after):
            assert child.stdout.readline()
        time.sleep(random.uniform(0, 0.02))
    finally:
        child.kill()
        child.communicate(timeout=30)
    assert hashes(folder) == before
    assert apply.undo(book.pending(), book).complete
    assert born(folder) == {name: name for name in changes}


def renamed(folder, book, changes=FOUR):
    write(folder, *changes)
    apply.rename(preview(folder, changes), book)
    return book.last()


def places(batch):
    return [item.place for item in apply.inspect(batch)]


def test_undo_twice_does_nothing_the_second_time(folder, book):
    batch = renamed(folder, book)
    done = apply.undo(batch, book)
    assert (done.renamed, done.undone, done.complete) == (4, True, True)
    assert done.message == "4 arquivos voltaram ao nome original."
    assert born(folder) == ORIGINALS and book.last() is None
    for again in (batch, book.batches()[0]):
        done = apply.undo(again, book)
        assert (done.renamed, done.complete) == (0, True) and "Não havia" in done.message
    assert born(folder) == ORIGINALS and len(book.batches()) == 1


def test_an_edit_made_afterwards_is_kept(folder, book):
    batch = renamed(folder, book, {"a.txt": "b.txt"})
    (folder / "b.txt").write_text("editado depois", encoding="utf-8")
    assert apply.undo(batch, book).complete
    assert (folder / "a.txt").read_text("utf-8") == "editado depois"
    assert os.listdir(folder) == ["a.txt"]


def test_only_capitals_are_undone(folder, book):
    batch = renamed(folder, book, {"foto.JPG": "Foto.jpg"})
    assert places(batch) == [apply.NEW]
    assert apply.undo(batch, book).complete
    assert os.listdir(folder) == ["foto.JPG"] and places(batch) == [apply.ORIGINAL]


def test_a_taken_original_name_is_never_replaced(folder, book):
    batch = renamed(folder, book, {"a.txt": "x.txt", "b.txt": "y.txt"})
    (folder / "A.txt").write_text("arquivo novo", encoding="utf-8")
    before = hashes(folder)
    done = apply.undo(batch, book)
    assert not done.complete and done.failed == (("a.txt", 'o nome original agora é de "A.txt"'),)
    assert sorted(os.listdir(folder)) == ["A.txt", "x.txt", "y.txt"]

    done = apply.undo(batch, book, only_possible=True)
    assert done.message == "1 arquivo voltou ao nome original; 1 arquivo não."
    assert (done.renamed, done.undone, done.complete, len(done.failed)) == (1, False, False, 1)
    assert sorted(os.listdir(folder)) == ["A.txt", "b.txt", "x.txt"] and hashes(folder) == before
    assert book.pending() is None

    os.rename(folder / "A.txt", folder / "guardado.txt")  # liberado, o resto pode voltar
    done = apply.undo(book.last(), book)
    assert (done.renamed, done.complete) == (1, True)
    assert sorted(os.listdir(folder)) == ["a.txt", "b.txt", "guardado.txt"]
    assert hashes(folder) == before and book.last() is None


def test_who_cannot_return_also_holds_the_name_it_has(folder, book):
    batch = renamed(folder, book, {"a.txt": "b.txt", "b.txt": "c.txt", "z.txt": "w.txt"})
    write(folder, "a.txt")
    done = apply.undo(batch, book, only_possible=True)
    assert [name for name, _ in done.failed] == ["a.txt", "b.txt"]
    assert sorted(os.listdir(folder)) == ["a.txt", "b.txt", "c.txt", "z.txt"]


def test_a_temporary_name_that_cannot_return_stays_pending(folder, book, tmp_path):
    write(folder, *FOUR)
    killed(folder, tmp_path, "rename", "move", 4)
    (folder / "d.txt").write_text("arquivo novo", encoding="utf-8")
    done = apply.undo(book.pending(), book, only_possible=True)
    assert [name for name, _ in done.failed] == ["d.txt"]
    batch = book.pending()
    assert places(batch) == ["original"] * 3 + ["provisório"]
    (folder / "d.txt").unlink()
    assert apply.undo(batch, book).complete and born(folder) == ORIGINALS


def test_a_file_moved_or_deleted_is_reported_and_not_guessed(folder, book):
    batch = renamed(folder, book)
    (folder / "sub").mkdir()
    os.rename(folder / "b.txt", folder / "sub" / "b.txt")
    (folder / "é novo.txt").unlink()
    done = apply.undo(batch, book)
    assert done.failed == tuple((name, "não encontrado na pasta") for name in ("a.txt", "d.txt"))
    assert apply.undo(batch, book, only_possible=True).renamed == 2
    assert sorted(os.listdir(folder)) == ["b.txt", "c.txt", "sub"]
    assert os.listdir(folder / "sub") == ["b.txt"]


def test_another_file_with_the_new_name_is_not_touched(folder, book):
    batch = renamed(folder, book, {"a.txt": "b.txt"})
    (folder / "b.txt").unlink()
    (folder / "b.txt").write_text("arquivo novo", encoding="utf-8")
    assert not apply.undo(batch, book, only_possible=True).complete
    assert (folder / "b.txt").read_text("utf-8") == "arquivo novo"
    assert os.listdir(folder) == ["b.txt"]


@pytest.mark.parametrize("step", range(1, 9))
def test_a_failure_while_undoing_restores_the_new_names(folder, book, monkeypatch, step):
    batch = renamed(folder, book)

    def fail(*_):
        raise OSError("falha")

    with monkeypatch.context() as patch:
        before_step(patch, step, fail)
        done = apply.undo(batch, book)
    assert not done.complete and done.message.endswith("Tudo ficou como estava antes.")
    assert born(folder) == RENAMED
    assert book.pending() is None and book.last().id == batch.id
    assert apply.undo(batch, book).complete and born(folder) == ORIGINALS


def test_a_pending_batch_blocks_the_next(folder, book, tmp_path):
    write(folder, *FOUR, "outro.txt")
    killed(folder, tmp_path, "rename", "move", 2)
    built = preview(folder, {"outro.txt": "mais um.txt"})
    with pytest.raises(journal.RenameError, match="lote anterior não terminou"):
        apply.rename(built, book)
    assert (folder / "outro.txt").exists()
    apply.finish(book.pending(), book)
    assert apply.rename(preview(folder, {"outro.txt": "mais um.txt"}), book).complete
    with pytest.raises(journal.RenameError, match="Só um lote interrompido"):
        apply.finish(book.last(), book)


def test_finishing_needs_every_file(folder, book, tmp_path):
    write(folder, *FOUR)
    killed(folder, tmp_path, "rename", "move", 2)
    (folder / "d.txt").unlink()
    before = born(folder)
    done = apply.finish(book.pending(), book)
    assert done.failed == (("d.txt", "não encontrado na pasta"),) and born(folder) == before
    assert book.pending()


def test_a_pending_batch_of_another_machine_is_set_aside(folder, book):
    write(folder, "a.txt", "b.txt")
    foreign = journal.new_batch(
        [
            journal.Entry(folder, "a.txt", "", "x.txt", 1, 2, 11, 3)
        ]  # o volume e o arquivo são outros
    )
    book.begin(foreign)
    assert places(foreign) == [apply.MISSING]
    assert not apply.undo(foreign, book).complete
    assert apply.rename(preview(folder, {"b.txt": "c.txt"}), book).complete
    assert sorted(os.listdir(folder)) == ["a.txt", "c.txt"]
    assert [batch.state for batch in book.batches()] == [journal.LOST, journal.DONE]


# Cada alteração faria o diário mexer onde não deve, ou o deixa sem sentido.
TAMPERED = [
    {"atual": "..\\fora.txt"},
    {"atual": "C:fora.txt"},
    {"atual": ".."},
    {"novo": "../fora.txt"},
    {"novo": "CON.txt"},
    {"provisorio": "fora.txt"},
    {"pasta": "relativa"},
    {"pasta": 7},
    {"identificador": "1"},
    {"volume": True},
    {"tamanho": None},
]


@pytest.mark.parametrize("change", TAMPERED)
def test_a_tampered_record_is_ignored_with_a_warning(folder, change):
    data = MemoryData()
    book = journal.Journal(data)
    batch = renamed(folder, book, {"a.txt": "b.txt"})
    record = data.item("lotes", batch.id)
    record["arquivos"][0].update(change)
    record["estado"] = journal.RUNNING
    data.put("lotes", batch.id, record)
    assert book.pending() is None and book.last() is None
    assert "1 registro estragado" in book.warning()
    assert born(folder) == {"b.txt": "a.txt"}


def test_a_name_the_tool_would_not_give_can_be_restored(folder, book):
    """Quem tira um nome ruim também precisa poder voltar atrás."""
    bad = "CON.txt" if os.name == "nt" else "fim."
    entry = moves.native(folder / bad)
    with open(entry, "w", encoding="utf-8") as file:
        file.write("x")
    info = os.stat(entry)
    item = plan.Item(folder / bad, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    apply.rename(plan.build([item], {item.path: "bom.txt"}), book)
    assert os.listdir(folder) == ["bom.txt"]
    assert apply.undo(book.last(), book).complete
    assert os.listdir(folder) == [bad]
    os.unlink(entry)
