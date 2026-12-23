import asyncio
import subprocess
import sys

import pytest

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import ui
from .test_logic import REPLY, ChatOnly, make_pdf


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        page = services.registry.page_class("pdf_summary")(services.tool_context("pdf_summary"))
        qtbot.addWidget(page)
        return page

    return factory


def test_page_summarizes_file_and_saves(loop, make_page, fake_deepseek, tmp_path, monkeypatch):
    source = tmp_path / "edital.pdf"
    source.write_bytes(make_pdf())
    page = make_page()
    page.set_file(source)
    assert fake_deepseek.requests == []
    fake_deepseek.reply = REPLY
    page.summarize()
    loop.run_until_complete(asyncio.wait([page.task]))
    text = page.output.toPlainText()
    assert "# Edital de exemplo" in text and "- um só" in text and "Requisitos" not in text
    assert "documento de teste" in fake_deepseek.requests[0]["messages"][1]["content"]
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    target = tmp_path / "saida" / "resumo.md"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert "ponto A" in target.read_text("utf-8")


def test_page_blocks_local_link_before_anything(make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"url": "http://localhost/admin"})
    page.summarize()
    assert page.task is None and "bloqueados" in page.status.text()
    assert fake_deepseek.requests == []


def test_page_without_key_or_source(make_page, fake_deepseek):
    page = make_page(key="")
    page.summarize()
    assert "Escolha" in page.status.text()
    page.url.setText("https://site.test")
    page.summarize()
    assert "chave" in page.status.text() and page.task is None
    assert fake_deepseek.requests == []


@pytest.mark.parametrize(
    "content,status,expected",
    [(b"lixo", 200, "ler o PDF"), (make_pdf(), 401, "inválida"), (make_pdf(), 200, "JSON")],
)
def test_page_errors(loop, make_page, fake_deepseek, tmp_path, content, status, expected):
    source = tmp_path / "a.pdf"
    source.write_bytes(content)
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, "não é json"
    page.set_file(source)
    page.summarize()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.ctx.app.trash.count_pending() == 0


def test_pypdf_is_imported_lazily():
    code = f"import sys, {ui.__name__}; print('pypdf' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.stdout.strip() == "False", result.stderr


def test_page_outside_the_app(loop, qtbot, tmp_path):
    source = tmp_path / "edital.pdf"
    source.write_bytes(make_pdf())
    page = ui.PdfSummaryPage(StandaloneContext("pdf_summary"))
    qtbot.addWidget(page)
    page.set_file(source)
    page.summarize()
    assert "Nenhuma IA configurada" in page.status.text() and page.task is None

    context = StandaloneContext("pdf_summary", ai=ChatOnly(), ai_model="outro")
    page = ui.PdfSummaryPage(context)
    qtbot.addWidget(page)
    page.set_file(source)
    page.summarize()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert "# Edital de exemplo" in page.output.toPlainText()
    assert context.ai.calls[0][1] == "outro" and page.save_button.isEnabled()
    context.close()
