"""Lista de mudanças do kit."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from featherbox_kit.qt import theme
from featherbox_kit.qt.edits_view import EditRow, EditsView, visible

ROWS = [
    EditRow("houveram", "houve", "Concordância"),
    EditRow("10/01", "10/02", "Número alterado", risky=True),
    EditRow("", ","),
]
USE, BEFORE, AFTER, NOTE = range(4)
WARN = "Para conferir"


@pytest.fixture
def view(qtbot):
    result = EditsView()
    qtbot.addWidget(result)
    result.set_rows(ROWS)
    result.emitted = []
    result.changed.connect(lambda: result.emitted.append(result.accepted()))
    return result


def cell(view, row, column):
    return view.table.item(row, column).text()


def test_risky_row_is_marked_with_a_word_and_waits(view):
    assert view.accepted() == [0, 2] and not view.emitted
    assert [cell(view, row, USE) for row in range(3)] == ["Sim", "Não", "Sim"]
    assert cell(view, 1, NOTE) == "Confira: Número alterado"
    assert "Confira" not in cell(view, 0, NOTE)
    assert view.count.text().startswith("Mudanças marcadas: 2 de 3.")
    assert f"{WARN}: 1" in view.count.text() and view.count.property("level") == "warn"


def test_space_toggles_the_current_row_in_any_column(view, qtbot):
    for column in (USE, AFTER):
        view.table.setCurrentCell(1, column)
        qtbot.keyClick(view.table, Qt.Key.Key_Space)
        assert cell(view, 1, USE) == ("Sim" if column == USE else "Não")
    assert view.emitted == [[0, 1, 2], [0, 2]]


def test_arrows_and_tab(view, qtbot):
    view.show()
    view.table.setFocus()
    qtbot.keyClick(view.table, Qt.Key.Key_Down)
    assert view.table.currentRow() == 1 and "10/02" in view.detail.toPlainText()
    qtbot.keyClick(view.table, Qt.Key.Key_Tab)
    assert view.focusWidget() is view.detail
    qtbot.keyClick(view.detail, Qt.Key.Key_Tab)
    assert view.focusWidget() is view.accept_button


def test_mouse_toggles_once(view, qtbot):
    view.resize(700, 400)
    view.show()
    box = view.table.visualItemRect(view.table.item(0, USE))
    point = box.center()
    point.setX(box.left() + 10)
    qtbot.mouseClick(view.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert view.emitted == [[2]] and cell(view, 0, USE) == "Não"


def test_risky_starts_out_unless_told_otherwise():
    assert EditRow("a", "b").accepted is True
    assert EditRow("a", "b", risky=True).accepted is False
    assert EditRow("a", "b", accepted=True, risky=True).accepted is True  # escolha já feita
    assert EditRow("a", "b", accepted=False).accepted is False


def test_accept_all_leaves_out_what_needs_checking(view):
    view.reject_button.click()
    assert view.accept_button.text() == "Aceitar todas, menos as de conferir"
    view.accept_button.click()
    assert view.emitted == [[], [0, 2]] and f"{WARN}: 1" in view.count.text()
    assert cell(view, 1, USE) == "Não"


def test_risky_ones_have_their_own_button(view):
    view.table.setCurrentCell(0, USE)
    view.reject_button.click()
    assert view.risky_button.text() == "Aceitar também a de conferir"
    view.risky_button.click()
    assert view.emitted == [[], [1]]
    assert WARN not in view.count.text() and view.count.property("level") == ""
    view.accept_button.click()  # não desfaz a decisão já tomada
    assert view.emitted[-1] == [0, 1, 2]
    view.set_rows([EditRow("a", "b", risky=True)] * 2)
    assert view.risky_button.text() == "Aceitar também as 2 de conferir"
    view.set_rows([EditRow("a", "b")])
    assert view.risky_button.isHidden() and view.accept_button.text() == "Aceitar todas"


def test_new_rows_replace_the_list_without_a_signal(view):
    view.set_rows([EditRow("a", "b", accepted=False)])
    assert view.accepted() == [] and view.table.rowCount() == 1
    view.set_rows([])
    assert view.accepted() == [] and view.count.text() == "Nenhuma mudança."
    assert not view.detail.toPlainText() and not view.accept_button.isEnabled()
    assert not view.emitted


def test_insertion_and_removal(view):
    view.set_rows([EditRow("não", ""), EditRow("", "não")])
    assert (cell(view, 0, BEFORE), cell(view, 0, AFTER)) == ("não", "(apagado)")
    assert (cell(view, 1, BEFORE), cell(view, 1, AFTER)) == ("(incluído)", "não")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("uma casa", "uma casa"),
        (" ", "·"),
        (" a  b ", "·a··b·"),
        ("fim \nnovo", "fim·↵novo"),
        ("a\tb\r\n", "a→b‹U+000D›↵"),
        ("a\u00a0b\u200bc\u202ed", "a‹U+00A0›b‹U+200B›c‹U+202E›d"),
        ("👩\u200d💻", "👩\u200d💻"),
    ],
)
def test_visible(text, expected):
    assert visible(text) == expected


def test_long_text_and_markup_are_plain(view):
    long = "<b>x</b> " + "palavra " * 200 + "fim"
    view.set_rows([EditRow(long, "<img src=x>", "<i>motivo</i>")])
    assert len(cell(view, 0, BEFORE)) == 160 and cell(view, 0, BEFORE).endswith("…")
    assert cell(view, 0, AFTER) == "<img src=x>"
    tip = view.table.item(0, BEFORE).toolTip()
    assert "&lt;b&gt;x" in tip and "<b>" not in tip and tip.endswith("fim</p>")
    assert f"Antes: {long}\n" in view.detail.toPlainText()


def test_accessible_names(view):
    name = view.table.item(1, USE).data(Qt.ItemDataRole.AccessibleTextRole)
    assert name == "Usar a mudança 2: de 10/01 para 10/02. Confira: Número alterado"
    assert view.table.accessibleName() and view.detail.accessibleName()


def test_highlight_follows_the_theme(view, monkeypatch):
    light = theme.palette_for("fluent", "light")
    monkeypatch.setattr(theme, "_current", light)
    palette = QApplication.palette()
    palette.setColor(palette.ColorRole.Window, Qt.GlobalColor.white)
    view.setPalette(palette)
    assert view.table.item(1, NOTE).foreground().color().name() == light.warn
    assert not view.emitted


def test_thousands_of_rows(view):
    rows = [
        EditRow(f"antes {n}", f"depois {n}", "motivo", n % 2 == 0, n % 2 == 1) for n in range(5000)
    ]
    started = time.perf_counter()
    view.set_rows(rows)
    view.show()
    QApplication.processEvents()
    assert time.perf_counter() - started < 2
    started = time.perf_counter()
    view.accept_all()
    view.accept_risky()
    view.table.setCurrentCell(4999, USE)
    QApplication.processEvents()
    assert time.perf_counter() - started < 2
    assert len(view.accepted()) == 5000 and len(view.emitted) == 2
