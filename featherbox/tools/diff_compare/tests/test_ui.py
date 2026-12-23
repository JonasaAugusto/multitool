import asyncio

import pytest

from featherbox.ui import dialogs

from .test_logic import _image


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def _page(qtbot, tool_context):
    ctx = tool_context("diff_compare")
    page = ctx.app.registry.page_class("diff_compare")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_text_and_json(qtbot, tool_context, tmp_path, monkeypatch, loop):
    ctx, page = _page(qtbot, tool_context)
    page.text_inputs.editors[0].setPlainText("um\ndois")
    page.text_inputs.editors[1].setPlainText("um\ntrês")
    page.compare_text()
    _wait(loop, page)
    assert page.text_table.rowCount() == 2 and "1 linha(s) alterada" in page.text_status.text()
    assert ctx.app.trash.count_pending() == 0  # comparar não gera arquivo
    page.export_text()
    target = tmp_path / "saida.diff"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.text_save.save() == target and "+três" in target.read_text("utf-8")

    page.apply_params({"modo": "json"})
    assert page.tabs.currentIndex() == 1
    page.json_inputs.editors[0].setPlainText('{"a": 1}')
    page.json_inputs.editors[1].setPlainText('{"a": 2}')
    page.compare_json()
    _wait(loop, page)
    assert page.json_table.item(0, 0).text() == "$.a"
    page.export_json()
    assert ctx.app.trash.count_pending() == 1

    page.json_inputs.editors[1].setPlainText("{")
    page.compare_json()
    _wait(loop, page)
    assert "JSON B inválido" in page.json_status.text()
    assert page.json_table.rowCount() == 0 and not page.json_save.isEnabled()
    assert page.json_button.isEnabled()


def test_page_images(qtbot, tool_context, tmp_path, loop):
    ctx, page = _page(qtbot, tool_context)
    page.compare_images()
    assert "duas imagens" in page.image_status.text()
    page.set_image(0, _image(tmp_path / "a.png"))
    page.set_image(1, _image(tmp_path / "b.png", color=(0, 0, 255, 255)))
    page.compare_images()
    _wait(loop, page)
    assert "100.00%" in page.image_status.text() and not page.previews[2].pixmap().isNull()
    page.export_image()
    assert ctx.app.trash.count_pending() == 1
