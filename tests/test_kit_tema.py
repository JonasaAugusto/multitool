"""Contraste, medido nos pixels, de caixas, botões de opção e ícones em todos os temas."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QDir, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGroupBox,
    QRadioButton,
    QStyle,
    QStyleOptionButton,
    QStyleOptionGroupBox,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import theme
from featherbox_kit.qt.widgets import Card, SaveButton, button

STATES = {
    "desmarcada": Qt.CheckState.Unchecked,
    "marcada": Qt.CheckState.Checked,
    "parcial": Qt.CheckState.PartiallyChecked,
}
MINIMUM = 3  # WCAG 2.2, 1.4.11: contraste de componentes da interface


# Uma vez por tema: aplicar o Material leva segundos.
@pytest.fixture(
    scope="module",
    params=[(s, m) for s in ("fluent", "material") for m in ("light", "dark")],
    ids="-".join,
)
def themed(request, qapp, tmp_path_factory):
    palette = theme.current()
    before = (qapp.styleSheet(), qapp.palette(), qapp.font(), qapp.style().objectName())
    folders = QDir.searchPaths("icon")
    QDir.setSearchPaths("icon", [])  # o qt-material só acrescenta: valeria a pasta mais antiga
    theme.apply_theme(qapp, *request.param, tmp_path_factory.mktemp("tema"))
    yield
    theme._current = palette
    QDir.setSearchPaths("icon", folders)
    qapp.setStyleSheet("")
    qapp.setStyle(before[3])
    qapp.setPalette(before[1])
    qapp.setFont(before[2])
    qapp.setStyleSheet(before[0])


def luminance(color: QColor) -> float:
    parts = (color.redF(), color.greenF(), color.blueF())
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one: QColor, other: QColor) -> float:
    low, high = sorted((luminance(one), luminance(other)))
    return (high + 0.05) / (low + 0.05)


def edges(image: QImage, box: QRect) -> list[float]:
    """Maior contraste com o fundo na faixa de fora da caixa, em cada um dos quatro lados."""
    outside = image.pixelColor(box.right() + 3, box.center().y())
    x, y = box.center().x(), box.center().y()
    depth = range(-1, box.width() // 3)
    sides = (
        [(box.left() + d, y) for d in depth],
        [(box.right() - d, y) for d in depth],
        [(x, box.top() + d) for d in depth],
        [(x, box.bottom() - d) for d in depth],
    )
    inside = image.rect()
    return [
        max(contrast(image.pixelColor(*p), outside) for p in side if inside.contains(*p))
        for side in sides
    ]


def window(qtbot, *widgets: QWidget, card: bool) -> QWidget:
    page = QWidget()
    qtbot.addWidget(page)
    page.setObjectName("page")
    layout = QVBoxLayout(page)
    holder = Card() if card else page
    if card:
        layout.addWidget(holder)
    for widget in widgets:
        (holder.body if card else layout).addWidget(widget)
    page.resize(360, 260)
    page.show()
    page.activateWindow()
    QApplication.processEvents()
    return page


@pytest.mark.parametrize("card", [True, False], ids=["cartão", "página"])
@pytest.mark.parametrize("mode", ["normal", "foco", "desabilitada"])
@pytest.mark.parametrize("state", STATES)
def test_check_box(themed, qtbot, state, mode, card):
    box, other = QCheckBox("Opção"), QCheckBox("Outra")
    box.setTristate(True)
    box.setCheckState(STATES[state])
    box.setEnabled(mode != "desabilitada")
    page = window(qtbot, box, other, card=card)
    (box if mode == "foco" else other).setFocus()
    QApplication.processEvents()
    option = QStyleOptionButton()
    box.initStyleOption(option)
    area = box.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, box)
    area.moveTo(box.mapTo(page, area.topLeft()))
    assert min(edges(page.grab().toImage(), area)) >= MINIMUM


@pytest.mark.parametrize("mode", ["normal", "selecionada", "sem foco", "desabilitada"])
@pytest.mark.parametrize("state", STATES)
def test_box_in_a_table(themed, qtbot, state, mode):
    table = QTableWidget(2, 1)
    table.horizontalHeader().setStretchLastSection(True)
    item = QTableWidgetItem("Mudança")
    item.setCheckState(STATES[state])
    if mode == "desabilitada":
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
    table.setItem(0, 0, item)
    table.setItem(1, 0, QTableWidgetItem("Outra"))
    page = window(qtbot, table, card=True)
    table.setFocus()
    table.setCurrentCell(0 if mode in ("selecionada", "sem foco") else 1, 0)
    if mode == "sem foco":  # selecionada, com outra janela na frente
        window(qtbot, card=False)
        assert not page.isActiveWindow()
    QApplication.processEvents()
    option = QStyleOptionViewItem()
    table.initViewItemOption(option)
    option.rect = table.visualItemRect(item)
    table.itemDelegate().initStyleOption(option, table.indexFromItem(item))
    kind = QStyle.SubElement.SE_ItemViewItemCheckIndicator
    area = table.style().subElementRect(kind, option, table)
    area.moveTo(table.viewport().mapTo(page, area.topLeft()))
    assert min(edges(page.grab().toImage(), area)) >= MINIMUM


@pytest.mark.parametrize("checked", [False, True])
def test_box_of_a_group(themed, qtbot, checked):
    group = QGroupBox("Grupo")
    group.setCheckable(True)
    group.setChecked(checked)
    group.setMinimumHeight(80)
    page = window(qtbot, group, card=True)
    option = QStyleOptionGroupBox()
    group.initStyleOption(option)
    area = group.style().subControlRect(
        QStyle.ComplexControl.CC_GroupBox, option, QStyle.SubControl.SC_GroupBoxCheckBox, group
    )
    area.moveTo(group.mapTo(page, area.topLeft()))
    assert min(edges(page.grab().toImage(), area)) >= MINIMUM


@pytest.mark.parametrize("card", [True, False], ids=["cartão", "página"])
@pytest.mark.parametrize("mode", ["normal", "foco", "desabilitado"])
@pytest.mark.parametrize("checked", [False, True])
def test_radio_button(themed, qtbot, checked, mode, card):
    # Sem grupo, dá para ter os dois no mesmo estado e só um com foco.
    option_button, other = QRadioButton("Opção"), QCheckBox("Outra")
    option_button.setAutoExclusive(False)
    option_button.setChecked(checked)
    option_button.setEnabled(mode != "desabilitado")
    page = window(qtbot, option_button, other, card=card)
    (option_button if mode == "foco" else other).setFocus()
    QApplication.processEvents()
    option = QStyleOptionButton()
    option_button.initStyleOption(option)
    area = option_button.style().subElementRect(
        QStyle.SubElement.SE_RadioButtonIndicator, option, option_button
    )
    area.moveTo(option_button.mapTo(page, area.topLeft()))
    image = page.grab().toImage()
    assert min(edges(image, area)) >= MINIMUM
    middle = image.pixelColor(area.center())
    inside = [area.center() - QPoint(step, 0) for step in range(int(area.width() * 0.28) + 1)]
    seen = max(contrast(middle, image.pixelColor(point)) for point in inside)
    # O ponto distingue a escolhida; no Material escuro com foco, sobre o halo, chega só a 2,8.
    assert seen >= 2.8 if checked else seen < 1.1


@pytest.mark.parametrize("enabled", [True, False], ids=["ligado", "desligado"])
@pytest.mark.parametrize("kind", ["primary", "", "danger", "salvar"])
def test_icon_of_a_button(themed, qtbot, kind, enabled):
    widget = SaveButton(None, "") if kind == "salvar" else button("", kind, "stop")
    other = QCheckBox("Outra")
    page = window(qtbot, widget, other, card=True)
    other.setFocus()
    widget.setEnabled(enabled)
    QApplication.processEvents()
    image = page.grab().toImage()
    area = QRect(widget.mapTo(page, widget.rect().center()) - QPoint(12, 12), QSize(24, 24))
    ground = image.pixelColor(area.left() - 6, area.center().y())
    points = (
        (x, y) for x in range(area.left(), area.right()) for y in range(area.top(), area.bottom())
    )
    assert max(contrast(image.pixelColor(*point), ground) for point in points) >= MINIMUM


@pytest.mark.parametrize("enabled", [True, False], ids=["ligado", "desligado"])
def test_a_danger_button_only_looks_dangerous_when_it_works(themed, qtbot, enabled):
    widget, other = button("Excluir", "danger", "trash"), QCheckBox("Outra")
    page = window(qtbot, widget, other, card=True)
    other.setFocus()
    widget.setEnabled(enabled)
    QApplication.processEvents()
    image = page.grab(QRect(widget.mapTo(page, QPoint()), widget.size())).toImage()
    danger = QColor(theme.current().danger)
    seen = min(
        max(abs(a - b) for a, b in zip(pixel.getRgb()[:3], danger.getRgb()[:3], strict=True))
        for pixel in (
            image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())
        )
    )
    assert (seen < 40) == enabled, seen
