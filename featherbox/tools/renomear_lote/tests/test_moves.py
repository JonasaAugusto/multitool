import os
import sys

import pytest

from .. import moves

windows = pytest.mark.skipif(sys.platform != "win32", reason="só existe no Windows")


def _write(folder, *found):
    for name in found:
        (folder / name).write_text(name, encoding="utf-8")


def born(folder):
    return {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()}


def test_an_existing_destination_is_never_replaced(folder):
    _write(folder, "a.txt", "b.txt")
    with pytest.raises(FileExistsError):
        moves.move(folder / "a.txt", folder / "b.txt", lambda info: True)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_an_unexpected_file_is_not_touched(folder):
    _write(folder, "a.txt")
    with pytest.raises(moves.Changed):
        moves.move(folder / "a.txt", folder / "b.txt", lambda info: False)
    assert born(folder) == {"a.txt": "a.txt"}


@windows
def test_a_held_file_can_be_renamed_but_not_opened_by_others(folder):
    _write(folder, "a.txt")
    with moves.held([folder / "a.txt"]):
        moves.move(folder / "a.txt", folder / "b.txt", lambda info: True)
        with pytest.raises(PermissionError):
            open(folder / "b.txt", encoding="utf-8")
    assert born(folder) == {"b.txt": "a.txt"}


@windows
def test_a_disk_that_changes_the_identifier_gives_the_name_back(folder):
    _write(folder, "a.txt")
    answers = iter([True, False])
    with pytest.raises(OSError, match="identificador"):
        moves.move(folder / "a.txt", folder / "b.txt", lambda info: next(answers))
    assert born(folder) == {"a.txt": "a.txt"}


def test_outside_windows_the_destination_is_not_replaced_either(folder):
    _write(folder, "a.txt", "b.txt")
    with pytest.raises(FileExistsError):
        moves._link_and_unlink(folder / "a.txt", folder / "b.txt", lambda info: True)
    with pytest.raises(moves.Changed):
        moves._link_and_unlink(folder / "a.txt", folder / "c.txt", lambda info: False)
    os.link(folder / "a.txt", folder / "c.txt")  # caiu entre o link e a retirada do nome
    moves._link_and_unlink(folder / "a.txt", folder / "c.txt", lambda info: True)
    assert born(folder) == {"c.txt": "a.txt", "b.txt": "b.txt"}


@windows
def test_a_path_beyond_260_characters(folder):
    deep = folder / ("x" * 120) / ("y" * 120)
    os.makedirs(moves.native(deep))
    entry = moves.native(deep / "a.txt")
    with open(entry, "w", encoding="utf-8") as file:
        file.write("longe")
    ino = os.stat(entry).st_ino
    moves.move(deep / "a.txt", deep / "b.txt", lambda info: info.st_ino == ino)
    assert os.listdir(moves.native(deep)) == ["b.txt"]
