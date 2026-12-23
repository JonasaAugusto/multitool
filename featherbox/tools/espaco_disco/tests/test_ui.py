"""Tela com pastas temporárias ou inventadas: nenhum teste abre o Explorer."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import explorer, logic, treemap, ui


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


# -- tela -----------------------------------------------------------------------
@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def wait(loop):
    """Roda o laço e os eventos do Qt até a condição valer."""

    def run(condition, timeout=5.0):
        async def pump():
            limit = time.monotonic() + timeout
            while not condition():
                assert time.monotonic() < limit, "a condição não valeu a tempo"
                QApplication.processEvents()
                await asyncio.sleep(0.005)

        loop.run_until_complete(pump())

    return run


@pytest.fixture
def page(qtbot, loop):
    page = ui.DiskPage(StandaloneContext("espaco_disco"))
    qtbot.addWidget(page)
    page.resize(900, 1000)
    page.show()
    yield page
    page.shutdown()


@pytest.fixture
def analyze(page, wait):
    def run(path):
        page.set_place(str(path))
        page.run_button.click()
        wait(lambda: page.report is not None)
        return page.report

    return run


def write(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def make_report(root, **values):
    fields = {
        "largest_files": (),
        "errors": (),
        "error_count": 0,
        "links_skipped": 0,
        "online_only_logical": 0,
        "cancelled": False,
    }
    return logic.Report(root=root, **{**fields, **values})


def test_nothing_is_read_before_the_click(page, tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "scan", lambda *a: pytest.fail("analisou sem clique"))
    assert page.places.count() >= 1 and not page.run_button.isEnabled()
    monkeypatch.setattr(dialogs, "ask_directory", lambda *a: str(tmp_path))
    page.choose_button.click()
    page.on_show()
    assert page.places.currentData() == str(tmp_path) and page.run_button.isEnabled()
    monkeypatch.setattr(dialogs, "ask_directory", lambda *a: "")
    page.choose_button.click()
    assert page.places.currentData() == str(tmp_path)
    assert page.task is None and page.results.isHidden()


def test_summary(page, analyze, tmp_path):
    write(tmp_path / "a" / "um.bin", 5000)
    write(tmp_path / "dois.bin", 100)
    report = analyze(tmp_path)
    assert report.root.logical == 5100
    text = page.summary.text()
    assert "em 2 arquivos" in text and "Tamanho aparente: 5,0 KB" in text
    assert page.status.text() == "Análise concluída." and page.run_button.text() == "Analisar"
    assert page.cloud.isHidden() and page.links.isHidden() and page.details_button.isHidden()


def test_summary_tells_what_was_not_read_and_what_is_online(page, analyze, tmp_path, monkeypatch):
    report = make_report(
        make_folder("raiz", files=[("a", 10)]),
        errors=("C:\\x: sem permissão",),
        error_count=3,
        links_skipped=1,
        online_only_logical=2048,
    )
    monkeypatch.setattr(logic, "scan", lambda *a: report)
    analyze(tmp_path)
    assert "Somente online: 2,0 KB" in page.cloud.text() and page.cloud.isVisible()
    assert "1 link ou junção" in page.links.text()
    assert "3 itens não puderam ser lidos" in page.unread.text()
    assert page.details.isHidden()
    page.details_button.click()
    assert page.details.isVisible()
    assert page.details.toPlainText() == "C:\\x: sem permissão\n… e mais 2."
    assert "não pôde ser lida" in page.status.text()


def test_missing_folder_and_unexpected_error(page, wait, tmp_path, monkeypatch):
    page.set_place(str(tmp_path / "sumiu"))
    page.run_button.click()
    wait(lambda: page.task.done() and page.run_button.text() == "Analisar")
    assert "não existe" in page.status.text() and page.results.isHidden()

    def broken(*args):
        raise RuntimeError("C:\\segredo.txt")

    monkeypatch.setattr(logic, "scan", broken)
    page.run_button.click()
    wait(lambda: page.run_button.text() == "Analisar")
    assert page.status.text() == "Falha inesperada (RuntimeError)."


def test_screen_answers_during_the_analysis_and_cancel_is_quick(page, wait, tmp_path, monkeypatch):
    def slow(root, progress, cancel):
        progress.files, progress.allocated, progress.current = 1234, 4096, "C:\\lenta"
        assert cancel.wait(5)
        return make_report(make_folder("raiz", files=[("a", 10)]), cancelled=True)

    monkeypatch.setattr(logic, "scan", slow)
    ticks = []
    page._timer.timeout.connect(lambda: ticks.append(1))
    page.set_place(str(tmp_path))
    page.run_button.click()
    wait(lambda: len(ticks) >= 2)
    assert page.status.text() == "Analisando: 1.234 arquivos, 4,0 KB"
    assert page.reading.full == "C:\\lenta" and page.reading.isVisible()
    assert page.run_button.text() == "Cancelar" and not page.places.isEnabled()
    started = time.monotonic()
    page.run_button.click()
    assert page.run_button.text() == "Cancelando…" and not page.run_button.isEnabled()
    wait(lambda: page.report is not None)
    assert time.monotonic() - started < 1
    assert "parcial" in page.status.text() and "Resultado parcial" in page.summary.text()
    assert not page._timer.isActive() and page.places.isEnabled()


def test_late_result_is_ignored(page, wait, loop, tmp_path, monkeypatch):
    """Uma pasta que não responde nem ao cancelamento não prende a tela."""
    monkeypatch.setattr(ui, "_CANCEL_PATIENCE", 0.1)
    release = threading.Event()
    old, new = make_report(make_folder("antiga")), make_report(make_folder("nova"))
    monkeypatch.setattr(logic, "scan", lambda *a: release.wait(5) and old)
    page.set_place(str(tmp_path))
    page.run_button.click()
    first = page.task
    page.run_button.click()
    wait(lambda: page.run_button.text() == "Analisar")
    assert "ainda não respondeu" in page.status.text()
    monkeypatch.setattr(logic, "scan", lambda *a: new)
    page.run_button.click()
    wait(lambda: page.report is not None)
    release.set()
    wait(first.done)
    loop.run_until_complete(asyncio.sleep(0.02))  # tempo de o aviso chegar à tela
    assert page.report is new


def test_closing_stops_the_analysis(page, wait, tmp_path, monkeypatch):
    seen = []

    def slow(root, progress, cancel):
        seen.append(cancel.wait(5))
        return make_report(make_folder("raiz"), cancelled=True)

    monkeypatch.setattr(logic, "scan", slow)
    page.set_place(str(tmp_path))
    page.run_button.click()
    page.shutdown()
    wait(page.task.done)
    assert seen == [True] and page.report is None and not page._timer.isActive()


def names(table):
    return [table.item(i, 0).text() for i in range(table.rowCount())]


def crumbs(page):
    found = [page.trail.itemAt(i).widget() for i in range(page.trail.count())]
    return [w for w in found if hasattr(w, "click")]


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "raiz"
    write(root / "fotos" / "praia" / "a.jpg", 40_000)
    write(root / "fotos" / "b.jpg", 20_000)
    write(root / "notas" / "c.txt", 5000)
    write(root / "d.bin", 30_000)
    return root


def test_lists_and_map(page, analyze, tree):
    analyze(tree)
    assert names(page.here) == ["fotos", "notas"]
    assert names(page.folders) == ["fotos", "fotos\\praia", "notas"]
    assert names(page.files) == ["fotos\\praia\\a.jpg", "d.bin", "fotos\\b.jpg", "notas\\c.txt"]
    assert [tile.name for tile in page.map.tiles] == ["fotos\\", "d.bin", "notas\\"]
    assert page.here_note.text() == "2 pastas" and not page.up_button.isEnabled()
    assert page.here.item(0, 4).text() == "2"


def test_go_in_and_back(page, analyze, tree, qtbot):
    analyze(tree)
    qtbot.mouseDClick(page.map, Qt.MouseButton.LeftButton, pos=center(page.map, 0))
    assert page.folder.name == "fotos" and names(page.here) == ["praia"]
    page.here.setCurrentCell(0, 0)
    qtbot.keyClick(page.here, Qt.Key.Key_Return)
    assert page.folder.name == "praia" and len(crumbs(page)) == 3
    page.up_button.click()
    assert page.folder.name == "fotos"
    assert page.map.tiles[page.map.current].name == "praia\\"  # de onde se veio
    crumbs(page)[0].click()
    assert page.folder is page.report.root
    page.go_up()
    assert page.folder is page.report.root


def test_selection_is_the_same_everywhere(page, analyze, tree, qtbot):
    analyze(tree)
    qtbot.mouseClick(page.map, Qt.MouseButton.LeftButton, pos=center(page.map, 1))
    assert page.selection[1] == str(tree / "d.bin")
    assert page.files.currentRow() == 1 and page.here.currentRow() == -1
    page.folders.setCurrentCell(0, 0)
    assert page.selection[1] == str(tree / "fotos")
    assert page.map.current == 0 and page.here.currentRow() == 0 and page.files.currentRow() == -1
    page.files.setCurrentCell(0, 0)
    assert page.selection[1] == str(tree / "fotos" / "praia" / "a.jpg")
    assert page.map.current == -1  # não está na pasta do mapa
    page._row_opened(page.files, 0)
    assert page.folder is page.report.root  # arquivo não se abre


def test_long_trail_and_strange_names(page):
    folder = make_folder("C:\\raiz")
    for name in ("um", "dois", "tres & quatro", "ci\u202enco", "seis"):
        child = make_folder(name)
        child.parent = folder
        folder = child
    page._show_report(make_report(make_folder("C:\\raiz")), [])
    page.open_folder(folder)
    assert [w.text() for w in crumbs(page)] == [
        "C:\\raiz",
        "tres && quatro",
        "ci<U+202E>nco",
        "seis",
    ]


def test_states_of_cloud_and_unread_items(page):
    cloud, part = logic.FileItem("n.mp4", 0, 10, True), logic.FileItem("p.mp4", 5, 10, True)
    locked = make_folder("fechada")
    locked.partial = True
    root = make_folder("C:\\raiz", folders=[locked])
    files = (("C:\\raiz\\p.mp4", part), ("C:\\raiz\\n.mp4", cloud))
    page._show_report(make_report(root, largest_files=files), [locked])
    assert [page.files.item(i, 5).text() for i in (0, 1)] == ["parte na nuvem", "só na nuvem"]
    assert page.here.item(0, 5).text() == "incompleta"


def test_huge_tree_is_shown_quickly(page, analyze, tmp_path, monkeypatch):
    folders = [make_folder(f"p{i:05}", files=[("x", i + 1)]) for i in range(20_000)]
    report = make_report(make_folder("C:\\raiz", folders=folders))
    monkeypatch.setattr(logic, "scan", lambda *a: report)
    started = time.monotonic()
    analyze(tmp_path)
    page.grab()
    assert time.monotonic() - started < 2
    assert page.here.rowCount() == page.folders.rowCount() == ui.MAX_ROWS
    assert len(page.map.tiles) == treemap.MAX_TILES
    assert page.here_note.text() == "As 200 maiores de 20.000 pastas."
    page.analyze()
    assert page.map.tiles == [] and page.here.rowCount() == 0  # o resultado antigo sai na hora


def test_reveal_receives_the_exact_path(page, analyze, wait, tree, monkeypatch):
    shown = []
    monkeypatch.setattr(explorer, "reveal", shown.append)
    strange = write(tree / "nota\u202efdp.exe", 90_000)
    analyze(tree)
    assert not page.reveal_button.isEnabled()
    page.files.setCurrentCell(0, 0)
    assert page.chosen.full.endswith("nota<U+202E>fdp.exe")
    page.reveal_button.click()
    wait(lambda: page.reveal_button.isEnabled())
    page.folders.setCurrentCell(1, 0)
    page.reveal_button.click()
    wait(lambda: page.reveal_button.isEnabled())
    assert shown == [str(strange), str(tree / "fotos" / "praia")]


def test_reveal_of_something_deleted_after_the_analysis(page, analyze, wait, tree):
    analyze(tree)
    page.here.setCurrentCell(1, 0)
    (tree / "notas" / "c.txt").unlink()
    (tree / "notas").rmdir()
    page.reveal_button.click()
    wait(lambda: page.reveal_status.isVisible())
    assert "não existe mais" in page.reveal_status.text() and page.reveal_button.isEnabled()
    page.here.setCurrentCell(0, 0)
    assert page.reveal_status.isHidden()


def test_the_screen_only_shows(page, analyze, tree):
    """Nenhum botão altera arquivos, e a análise não toca na pasta."""
    before = {path: path.stat().st_mtime_ns for path in tree.rglob("*")}
    analyze(tree)
    texts = {w.text() for w in page.findChildren(QPushButton)} - {""}
    assert texts == {
        "Escolher pasta…",
        "Analisar",
        "Ver o que não foi lido",
        "Pasta acima",
        page.trail.itemAt(0).widget().text(),
        "Mostrar no Explorer",
    }
    assert {path: path.stat().st_mtime_ns for path in tree.rglob("*")} == before


def test_in_the_app_nothing_is_kept(qtbot, tool_context, wait, tree):
    ctx = tool_context("espaco_disco")
    page = ctx.app.registry.page_class("espaco_disco")(ctx)
    qtbot.addWidget(page)
    page.set_place(str(tree))
    page.run_button.click()
    wait(lambda: page.report is not None)
    assert names(page.here) == ["fotos", "notas"]
    assert ctx.app.trash.count_pending() == 0
    assert not ctx.manifest.params  # a busca não aponta uma pasta
    page.shutdown()
