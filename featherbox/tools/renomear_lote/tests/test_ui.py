import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QAbstractItemModelTester

from featherbox_kit.qt.host import StandaloneContext

from .. import cloud
from ..table import CURRENT, EXTENSION, FOLDER, NEW, STATE, USE
from ..ui import RenamePage
from .test_apply import born, write


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    for name in cloud._VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def open_page(qtbot):
    pages = []

    def factory(data=None, ai=None):
        context = StandaloneContext("renomear_lote", data=data, ai=ai, ai_model="flash")
        page = RenamePage(context)
        qtbot.addWidget(page)
        pages.append(page)
        settle(qtbot, page)
        return page

    yield factory
    for page in pages:
        page.shutdown()
        page.ctx.close()


def settle(qtbot, page):
    """Espera a leitura e a conferência."""
    qtbot.waitUntil(
        lambda: not page.busy and page.plan is not None or not page.sources, timeout=9000
    )


def add(qtbot, page, *paths):
    page.add_paths(paths)
    settle(qtbot, page)


def cell(page, name, column):
    for index, line in enumerate(page.names.lines):
        if line.item.path.name == name:
            return page.names.index(index, column)
    raise AssertionError(name)


def shown(page, column):
    return {
        line.item.path.name: cell(page, line.item.path.name, column).data()
        for line in page.names.lines
    }


def type_name(qtbot, page, name, new):
    assert page.names.setData(cell(page, name, NEW), new)
    settle(qtbot, page)


def tick(qtbot, page, name, used):
    state = Qt.CheckState.Checked if used else Qt.CheckState.Unchecked
    page.names.setData(cell(page, name, USE), state, Qt.ItemDataRole.CheckStateRole)
    settle(qtbot, page)


# -- prévia -----------------------------------------------------------------


def test_the_table_shows_every_file(qtbot, open_page, folder):
    write(folder, "foto.JPG", "dados.tar.gz", "LEIAME")
    page = open_page()
    QAbstractItemModelTester(page.names, QAbstractItemModelTester.FailureReportingMode.Fatal)
    add(qtbot, page, folder)
    assert shown(page, CURRENT) == {"foto.JPG": "foto", "dados.tar.gz": "dados", "LEIAME": "LEIAME"}
    assert shown(page, EXTENSION) == {
        "foto.JPG": ".JPG",
        "dados.tar.gz": ".tar.gz",
        "LEIAME": "(sem)",
    }
    assert set(shown(page, STATE).values()) == {"Sem mudança"}
    assert page.table.isColumnHidden(FOLDER) and "Mudam: 0" in page.summary.text()


def test_editing_checks_the_whole_batch(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "b")
    assert shown(page, STATE)["a.txt"].startswith("Problema: ")
    type_name(qtbot, page, "b.txt", "c.txt")
    assert shown(page, STATE) == {"a.txt": "Vai mudar", "b.txt": "Vai mudar"}
    assert shown(page, NEW) == {"a.txt": "b", "b.txt": "c"}
    type_name(qtbot, page, "a.txt", "ata.final")  # o ponto faz parte do nome digitado
    assert page.plan.rows[0].new_name == "ata.final.txt"
    type_name(qtbot, page, "a.txt", "  ")
    assert shown(page, STATE)["a.txt"] == "Sem mudança"
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_unticking_releases_the_batch(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt", "c.txt")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "CON")
    type_name(qtbot, page, "b.txt", "novo")
    assert not page.plan.ready and "Com problema: 1" in page.summary.text()
    page.only_problems.setChecked(True)
    assert page.table.filter.rowCount() == 1
    page.leave_button.click()
    settle(qtbot, page)
    assert page.plan.ready and page.table.filter.rowCount() == 0
    assert shown(page, STATE)["a.txt"] == "Fica de fora"
    tick(qtbot, page, "a.txt", True)
    assert not page.plan.ready


def test_rules_fill_the_ticked_lines(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt", "c.txt")
    page = open_page()
    add(qtbot, page, folder)
    page.rules_button.click()
    assert "ao menos uma regra" in page.rules_status.text()
    tick(qtbot, page, "b.txt", False)
    page.prefix.setText("foto ")
    page.number.setCurrentIndex(2)
    page.rules_button.click()
    settle(qtbot, page)
    assert [row.new_name for row in page.plan.rows] == ["foto a 001.txt", "foto c 002.txt"]
    page.restore_button.click()
    settle(qtbot, page)
    assert page.plan.changes == 0 and set(born(folder)) == {"a.txt", "b.txt", "c.txt"}


def test_two_folders_show_where_each_file_is(qtbot, open_page, folder):
    (folder / "sub").mkdir()
    write(folder, "a.txt")
    (folder / "sub" / "a.txt").write_text("x")
    page = open_page()
    add(qtbot, page, folder)
    assert len(page.names.lines) == 1 and "subpasta ficou de fora" in page.files_status.text()
    page.recursive.setChecked(True)
    settle(qtbot, page)
    assert len(page.names.lines) == 2 and not page.table.isColumnHidden(FOLDER)
    page.clear_button.click()
    assert page.names.lines == [] and "Escolha os arquivos" in page.summary.text()


def test_the_chosen_line_is_written_in_full(qtbot, open_page, folder):
    write(folder, "a.txt", "a\u202egpj.exe")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "CON")
    page.table.setCurrentIndex(page.table.filter.mapFromSource(cell(page, "a.txt", NEW)))
    assert "a.txt  →  CON.txt" in page.detail.text() and "reservado" in page.detail.text()
    assert shown(page, CURRENT)["a\u202egpj.exe"] == "a[U+202E]gpj"


def test_a_synced_folder_is_announced(qtbot, open_page, folder, monkeypatch):
    write(folder, "a.txt")
    page = open_page()
    add(qtbot, page, folder)
    assert page.cloud_note.isHidden()
    monkeypatch.setenv("OneDrive", str(folder.parent))
    page.clear()
    add(qtbot, page, folder)
    assert "outros aparelhos" in page.cloud_note.text()


def test_changes_during_the_check_are_checked_again(qtbot, open_page, folder):
    write(folder, *(f"{i}.txt" for i in range(30)))
    page = open_page()
    add(qtbot, page, folder)
    for i in range(30):  # sem esperar entre uma e outra
        page.names.setData(cell(page, f"{i}.txt", NEW), f"n{i}")
    assert page.plan is None
    settle(qtbot, page)
    assert page.plan.changes == 30
