import asyncio

from featherbox.ui import dialogs

from .test_logic import _pdf, _widths


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("pdf_split_merge")
    page = ctx.app.registry.page_class("pdf_split_merge")(ctx)
    qtbot.addWidget(page)
    bad = tmp_path / "ruim.pdf"
    bad.write_bytes(b"x")
    page.add_files([_pdf(tmp_path / "a.pdf", [100]), bad, _pdf(tmp_path / "b.pdf", [200])])
    assert page.files.count() == 2 and "ruim.pdf" in page.merge_status.text()
    page.files.item(1).setSelected(True)
    page.move_selected(-1)
    page.merge()
    wait()
    target = tmp_path / "saida" / "final.pdf"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.merge_save.save() == target and _widths(target.read_bytes()) == [200, 100]

    page.split()
    assert "Escolha um PDF" in page.split_status.text()
    page.apply_params({"modo": "dividir", "paginas": "9"})
    page.set_split_file(_pdf(tmp_path / "c.pdf", [100, 101]))
    page.split()
    wait()
    assert "fora do documento" in page.split_status.text() and not page.split_save.isEnabled()
    page.ranges.setText("2")
    page.split()
    wait()
    assert page.split_save.isEnabled() and ctx.app.trash.count_pending() == 1
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
