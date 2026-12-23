import asyncio
import json
import xml.etree.ElementTree as ElementTree

import pytest

from featherbox.ui import dialogs

from .test_scan import _project


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_folder_and_exports(qtbot, tool_context, tmp_path, monkeypatch, loop):
    ctx = tool_context("project_diagram")
    page = ctx.app.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.generate_from_folder()
    assert "Escolha uma pasta" in page.status.text()
    page.set_folder(_project(tmp_path / "proj"))
    page.generate_from_folder()
    _wait(loop, page)
    assert page.code.toPlainText().startswith("flowchart LR")
    assert ".env" not in page.code.toPlainText() and page.view.scene().items()
    for index in range(page.format.count()):
        page.format.setCurrentIndex(index)
        page.export()
        fmt = page.format.currentData()
        target = tmp_path / "saida" / f"d.{fmt}"
        monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, t=target, **k: str(t))
        assert page.save.save() == target
        data = target.read_bytes()
        if fmt == "png":
            assert data.startswith(b"\x89PNG")
        elif fmt == "svg":
            assert ElementTree.fromstring(data).tag.endswith("svg")
        else:
            assert b"flowchart" in data


def test_page_ai(qtbot, make_services, fake_deepseek, loop):
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")
    ctx = services.tool_context("project_diagram")
    page = services.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.apply_params({"descricao": "uma API que grava num banco"})
    assert fake_deepseek.requests == []  # preencher não envia nada
    fake_deepseek.reply = json.dumps(
        {
            "direction": "LR",
            "nodes": [{"id": "a", "label": "API"}, {"id": "b", "label": "Banco", "shape": "db"}],
            "edges": [{"from": "a", "to": "b", "label": "SQL"}],
        }
    )
    page.generate_from_text()
    _wait(loop, page)
    assert 'n0 -->|"SQL"| n1' in page.code.toPlainText()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash"
    assert "uma API que grava num banco" in request["messages"][1]["content"]

    fake_deepseek.reply = "não é json"
    page.generate_from_text()
    _wait(loop, page)
    assert "JSON" in page.status.text() and page.ai_button.isEnabled()


def test_page_ai_without_key(qtbot, tool_context, loop):
    ctx = tool_context("project_diagram")
    page = ctx.app.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.description.setPlainText("algo")
    page.generate_from_text()
    _wait(loop, page)
    assert "chave" in page.status.text()
