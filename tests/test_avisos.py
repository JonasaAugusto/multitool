"""Avisos das telas: fora do Featherbox, nada de Configurações, .env ou Lixeira."""

from __future__ import annotations

import ast
import asyncio
import importlib
import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit, QPushButton, QWidget

from featherbox import export
from featherbox.core.registry import ToolRegistry
from featherbox_kit.cli_ai import deepseek_client
from featherbox_kit.qt.host import StandaloneContext

APP_ONLY = re.compile(r"Configurações|Lixeira|no \.env|bandeja", re.IGNORECASE)
MANIFESTS = ToolRegistry().manifests


def texts(page: QWidget) -> str:
    found = [page.toolTip()]
    for widget in page.findChildren(QWidget):
        found.append(widget.toolTip())
        if isinstance(widget, QLabel | QPushButton):
            found.append(widget.text())
        elif isinstance(widget, QLineEdit | QPlainTextEdit):
            found.append(widget.placeholderText())
    return "\n".join(filter(None, found))


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    for task in asyncio.all_tasks(loop):
        task.cancel()
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


def page_class(tool_id: str) -> type:
    module, _, name = MANIFESTS[tool_id].entry.partition(":")
    return getattr(importlib.import_module(f"featherbox.tools.{tool_id}.{module}"), name)


@pytest.mark.parametrize("tool_id", sorted(MANIFESTS))
def test_screen_outside_the_app_does_not_mention_it(qtbot, tmp_path, monkeypatch, loop, tool_id):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    context = StandaloneContext(tool_id, ai=deepseek_client(), models_dir=tmp_path)
    page = page_class(tool_id)(context)
    qtbot.addWidget(page)
    try:
        assert not APP_ONLY.findall(texts(page))
    finally:
        page.shutdown()
        loop.run_until_complete(context.cancel_tasks())
        context.close()


@pytest.mark.parametrize(
    "tool_id",
    ["conversor", "fake_data", "ocr", "pdf_summary", "qr_code", "task_extractor", "transcricao"],
)
def test_screen_in_the_app_keeps_the_trash_note(qtbot, tool_context, loop, tool_id):
    page = page_class(tool_id)(tool_context(tool_id))
    qtbot.addWidget(page)
    assert "Se não salvar, o arquivo fica na Lixeira até expirar." in texts(page)
    page.shutdown()


def test_ping_in_the_app_says_where_to_change_the_interval(qtbot, tool_context, loop):
    page = page_class("ping")(tool_context("ping"))
    qtbot.addWidget(page)
    assert "Intervalo: 10 min (ajuste em Configurações)." in texts(page)


def test_status_panel_suggests_the_ping_only_in_the_app(qtbot, tool_context, loop):
    def shown(context) -> bool:
        page = page_class("painel_status")(context)
        qtbot.addWidget(page)
        text = texts(page)
        assert "As requisições só saem quando você clica em verificar." in text
        return "use a ferramenta Ping / Uptime." in text

    assert shown(tool_context("painel_status"))
    standalone = StandaloneContext("painel_status")
    assert not shown(standalone)
    standalone.close()


def test_messages_shown_later_do_not_mention_the_app_either():
    """Pega também os textos que a tela só mostra depois de um clique ou de um erro."""
    found = []
    for folder in (export.ROOT / "featherbox" / "tools", export.ROOT / export.KIT):
        for file in folder.rglob("*.py"):
            if "tests" not in file.parts:
                name = file.relative_to(export.ROOT).as_posix()
                found += [(name, text) for text in _messages(file) if APP_ONLY.search(text)]
    # O ping só acrescenta este trecho quando o serviço é o do app.
    assert found == [("featherbox/tools/ping/ui.py", " (ajuste em Configurações)")]


def _messages(file: Path) -> list[str]:
    tree = ast.parse(file.read_text("utf-8"))
    alone = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # documentação
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in alone
    ]
