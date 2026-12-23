import asyncio
import json

from featherbox.ui import dialogs

from .test_logic import _photo


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    ctx = tool_context("file_metadata")
    page = ctx.app.registry.page_class("file_metadata")(ctx)
    qtbot.addWidget(page)
    bad = tmp_path / "ruim.jpg"
    bad.write_bytes(b"x")
    page.load([_photo(tmp_path / "foto.jpg"), bad])
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
    assert page.tree.topLevelItemCount() == 1
    assert "ruim.jpg" in page.status.text() and "GPS" in page.warning.text()
    assert ctx.app.trash.count_pending() == 0
    page.export_json()
    target = tmp_path / "saida.json"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target
    data = json.loads(target.read_text("utf-8"))
    assert data[0]["GPS"]["Coordenadas"] == "-10.500000, -40.250000"
