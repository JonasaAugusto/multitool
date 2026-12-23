"""Tela com pastas temporárias ou inventadas: nenhum teste abre o Explorer."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from .. import explorer, logic, treemap


@pytest.fixture(autouse=True)
def no_explorer(monkeypatch):
    def refuse(path):
        pytest.fail("o teste tentou abrir o Explorer")

    monkeypatch.setattr(explorer, "_select_in_explorer", refuse)


def make_folder(name, *, folders=(), files=(), other=(0, 0)):
    """Pasta pronta, com as somas; ``other`` é (quantidade, bytes) dos arquivos sem nome."""
    folder = logic.Folder(name)
    folder.folders = list(folders)
    for child in folders:
        child.parent = folder
    folder.largest = [logic.FileItem(n, size, size, False) for n, size in files]
    folder.other_files, folder.other_allocated = other
    folder.allocated = folder.logical = (
        sum(item.allocated for item in (*folder.folders, *folder.largest)) + other[1]
    )
    folder.file_count = sum(f.file_count for f in folders) + len(folder.largest) + other[0]
    return folder


def center(chart, index):
    return chart.area(index).center().toPoint()


# -- mapa de blocos -----------------------------------------------------------
def test_tiles_show_folders_files_and_the_rest():
    photos = make_folder("fotos", files=[("a.jpg", 500)])
    empty = make_folder("vazia")
    root = make_folder("raiz", folders=[photos, empty], files=[("b.bin", 900)], other=(7, 70))
    found = treemap.tiles(root)
    assert [(tile.name, tile.allocated) for tile in found] == [
        ("b.bin", 900),
        ("fotos\\", 500),
        ("Outros: 7 arquivos", 70),
    ]
    assert found[1].item is photos and found[2].item is None


def test_tiles_beyond_the_limit_become_one_block():
    folders = [make_folder(f"p{i}", files=[("x", 1000 + i)]) for i in range(300)]
    root = make_folder("raiz", folders=folders, files=[("f", 5)], other=(2, 4))
    found = treemap.tiles(root)
    assert len(found) == treemap.MAX_TILES
    assert found[-1].name == "Outros: 101 pastas e 3 arquivos"
    assert sum(tile.allocated for tile in found) == root.allocated


def test_deceptive_names_are_shown_as_text():
    root = make_folder("raiz", files=[("nota\u202efdp.exe", 10)])
    tile = treemap.tiles(root)[0]
    assert tile.name == "nota<U+202E>fdp.exe"
    assert "&lt;U+202E&gt;" in treemap.plain_tip(tile.tip())


def test_map_with_mouse_and_keyboard(qtbot):
    left = make_folder("esquerda", files=[("x", 600)])
    root = make_folder("raiz", folders=[left], files=[("direita.bin", 400)])
    chart = treemap.Treemap()
    qtbot.addWidget(chart)
    chart.resize(600, 320)
    chart.show()
    chart.set_folder(root)
    chosen, opened, up = [], [], []
    chart.selected.connect(chosen.append)
    chart.opened.connect(opened.append)
    chart.up_requested.connect(lambda: up.append(True))

    qtbot.mouseClick(chart, Qt.MouseButton.LeftButton, pos=center(chart, 1))
    assert chosen == [root.largest[0]]
    qtbot.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=center(chart, 1))
    assert opened == []  # arquivo não se abre
    qtbot.keyClick(chart, Qt.Key.Key_Left)
    assert chosen[-1] is left and chart.current == 0
    qtbot.keyClick(chart, Qt.Key.Key_Left)
    assert chart.current == 0  # não há nada além da borda
    qtbot.keyClick(chart, Qt.Key.Key_Return)
    qtbot.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=center(chart, 0))
    assert opened == [left, left]
    qtbot.keyClick(chart, Qt.Key.Key_Backspace)
    assert up == [True]
    assert not chart.grab().isNull()


def test_every_block_is_reached_with_the_arrows(qtbot):
    root = make_folder("raiz", files=[(str(i), 1000 // (i + 1)) for i in range(20)])
    chart = treemap.Treemap()
    qtbot.addWidget(chart)
    chart.resize(700, 400)
    chart.set_folder(root)
    reached, pending = {0}, [0]
    while pending:
        start = pending.pop()
        for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            chart.current = start
            found = chart._neighbor(*step)
            if found not in reached:
                reached.add(found)
                pending.append(found)
    assert reached == set(range(20))


def test_layout_is_not_redone_when_painting(qtbot, monkeypatch):
    calls = []
    real = treemap.squarify
    monkeypatch.setattr(treemap, "squarify", lambda *a: calls.append(a) or real(*a))
    chart = treemap.Treemap()
    qtbot.addWidget(chart)
    chart.set_folder(make_folder("raiz", files=[("a", 10)]))
    chart.resize(500, 330)
    chart.show()
    chart.grab()
    done = len(calls)
    chart.grab()
    chart.select(chart.tiles[0].item)
    chart.grab()
    assert len(calls) == done and chart.current == 0
    chart.set_folder(None)
    assert chart.current == -1 and not chart.grab().isNull()
