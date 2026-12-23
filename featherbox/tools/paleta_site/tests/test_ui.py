"""Tela do extrator de paleta, dentro do app."""

import asyncio

from PySide6.QtGui import QGuiApplication

from featherbox_kit.net import NetError

from .. import fetch, logic


def test_page(qtbot, tool_context, monkeypatch):
    ctx = tool_context("paleta_site")
    widget = ctx.app.registry.page_class("paleta_site")(ctx)
    qtbot.addWidget(widget)
    started = []

    def immediate(coroutine, on_done=None, on_error=None):
        started.append(1)
        try:
            result = asyncio.run(coroutine)
        except Exception as error:
            on_error(error)
        else:
            on_done(result)

    monkeypatch.setattr(ctx.app, "run_async", immediate)

    async def fake_extract(text):
        if "falha" in text:
            raise NetError("Endereço local ou privado bloqueado.")
        return logic.analyze(["a{color:#123456;font-family:'<b>F</b>'} :root{--c:#654321}"])

    monkeypatch.setattr(fetch, "extract", fake_extract)
    widget.apply_params({"url": "exemplo.test"})
    assert started == [] and not widget.export_button.isEnabled()
    widget.extract()
    assert widget.colors.rowCount() == 2 and widget.variables.rowCount() == 1
    assert widget.fonts.item(0, 0).toolTip() == ""
    widget.colors.selectRow(0)
    widget.copy_color()
    assert QGuiApplication.clipboard().text().startswith("#")
    assert ctx.files.pending() == []  # nada gerado sem pedir
    widget.export()
    artifact = ctx.files.pending()[0]
    assert artifact.name.endswith(".json") and widget.save_button.isEnabled()

    widget.url.setText("falha.test")
    widget.extract()
    assert "bloqueado" in widget.status.text() and widget.colors.rowCount() == 0
    assert widget.extract_button.isEnabled() and not widget.save_button.isEnabled()
    widget.url.setText("ftp://x")
    count = len(started)
    widget.extract()
    assert len(started) == count and "http" in widget.status.text()
