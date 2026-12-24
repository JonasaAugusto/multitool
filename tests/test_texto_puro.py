"""Texto que veio de arquivo, da rede ou da IA aparece como é, sem o Qt o ler como HTML."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QMessageBox

import featherbox
from featherbox.tools.diff_compare import logic as diff
from featherbox.tools.diff_compare.ui import DiffPage
from featherbox.tools.file_metadata.logic import Report, Section
from featherbox.tools.file_metadata.ui import MetadataPage
from featherbox.ui import dialogs
from featherbox.ui.api import plain_tip

MARKED = 'Ana <b>negrito</b> & <img src="x.png">\n  fim'
# Dicas que só têm texto do próprio app, ou que já escapam o que mostram.
SAFE = {"plain_tip"}
OWN_TEXT = {"home.py", "sidebar.py", "tray.py"}


def shown(tip: str) -> str:
    """O que a dica mostra na tela."""
    document = QTextDocument()
    document.setHtml(tip)
    return document.toPlainText()


def test_plain_tip(qtbot):
    assert shown(plain_tip(MARKED)).replace("\u2028", "\n") == MARKED
    assert plain_tip("") == ""


def test_metadata_values(qtbot, tool_context):
    page = MetadataPage(tool_context("file_metadata"))
    qtbot.addWidget(page)
    page._set_reports([Report("foto.jpg", "imagem", [Section("Geral", [("Autor", MARKED)])])])
    item = page.tree.topLevelItem(0).child(0).child(0)
    assert item.toolTip(1) == plain_tip(MARKED)


def test_compared_values(qtbot, tool_context):
    page = DiffPage(tool_context("diff_compare"))
    qtbot.addWidget(page)
    page._show_json(diff.json_diff('{"a": 1}', '{"a": "<b>x</b>"}'))
    tips = [page.json_table.item(0, column).toolTip() for column in range(4)]
    assert any("&lt;b&gt;x&lt;/b&gt;" in tip for tip in tips)
    assert not any("<b>" in tip for tip in tips)


def _unescaped_tips(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        name = ast.unparse(node.func)
        if not (name.endswith(".setToolTip") or name == "QToolTip.showText"):
            continue
        tip = node.args[0 if len(node.args) == 1 else 1]
        calls = {ast.unparse(n.func) for n in ast.walk(tip) if isinstance(n, ast.Call)}
        if any(isinstance(n, ast.Name) for n in ast.walk(tip)) and not (
            calls & (SAFE | {"html.escape"})
        ):
            found.append(f"{path.name}:{node.lineno}: {ast.unparse(node)}")
    return found


def test_every_variable_tip_is_escaped():
    found = []
    for path in Path(featherbox.__file__).parent.rglob("*.py"):
        if "tests" not in path.parts and path.name not in OWN_TEXT:
            found += _unescaped_tips(path)
    assert not found


@pytest.mark.parametrize("show", [dialogs.info, dialogs.error, dialogs.confirm])
def test_messages_show_the_text_as_it_is(qtbot, monkeypatch, show):
    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: seen.append(box))
    for name in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, name, lambda *a: pytest.fail("adivinharia o formato"))
    show(None, "Título", MARKED)
    assert seen[0].text() == MARKED and seen[0].textFormat() == Qt.TextFormat.PlainText
