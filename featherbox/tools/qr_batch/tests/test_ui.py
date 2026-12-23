import asyncio

from featherbox.ui import dialogs

from .. import logic
from .test_logic import UUID


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("qr_batch")
    page = ctx.app.registry.page_class("qr_batch")(ctx)
    qtbot.addWidget(page)
    page.generate()
    assert "SSID" in page.status.text() and ctx.app.trash.count_pending() == 0
    page.fields["wifi"]["ssid"].setText("Casa")
    page.fields["wifi"]["senha"].setText("segredo-123")
    page.generate()
    assert ctx.app.trash.count_pending() == 1 and page.code.toPlainText() == ""
    assert "Casa" not in page.save.artifact.name

    page.apply_params({"tipo": "pix", "valor": "9,90"})
    assert page.kind() == "pix" and not page.save.isEnabled()
    for column, text in (("chave", UUID), ("nome", "Fulano"), ("cidade", "Cidade")):
        page.fields["pix"][column].setText(text)
    page.format.setCurrentIndex(1)
    page.generate()
    assert "54049.90" in page.code.toPlainText() and not page.preview.pixmap().isNull()
    target = tmp_path / "pix.svg"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and b"<svg" in target.read_bytes()

    page.make_template()
    assert page.batch_save.artifact.name == "modelo-pix.csv"
    csv_file = tmp_path / "lote.csv"
    csv_file.write_bytes(logic.template("pix"))
    page.run_batch(csv_file)
    wait()
    assert page.batch_save.artifact.name.endswith(".zip")
    assert "2 código(s)" in page.batch_status.text()
    csv_file.write_text("nada\n1\n", "utf-8")
    page.run_batch(csv_file)
    wait()
    assert "Faltam colunas" in page.batch_status.text() and not page.batch_save.isEnabled()
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
