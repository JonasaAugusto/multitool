import asyncio
import json
import sys
import threading
import time
import xml.etree.ElementTree as ElementTree

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea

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


@pytest.fixture
def ai_page(qtbot, make_services, fake_deepseek):
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")
    ctx = services.tool_context("project_diagram")
    page = services.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    yield page
    page.shutdown()


def _send(loop, panel):
    task = panel.send_now()
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(asyncio.sleep(0))


def _names(page):
    return [item.text() for item in page._items() if item.checkState() == Qt.CheckState.Checked]


def _item(page, name):
    return next(item for item in page._items() if item.text() == name)


def _read(loop, page, folder):
    page.set_folder(folder)
    page.read_names()
    _wait(loop, page)


def test_description_needs_preview_and_click(ai_page, fake_deepseek, loop):
    page = ai_page
    page.apply_params({"descricao": "uma API que grava num banco; ana@exemplo.com"})
    fake_deepseek.reply = json.dumps(
        {
            "direction": "LR",
            "nodes": [{"id": "a", "label": "API"}, {"id": "b", "label": "Banco", "shape": "db"}],
            "edges": [{"from": "a", "to": "b", "label": "SQL"}, {"from": "a", "to": "c"}],
        }
    )
    page.generate_from_text()
    preview = page.text_ai.preview.toPlainText()
    assert fake_deepseek.requests == [] and "ana@" not in preview  # preencher e ver não enviam
    _send(loop, page.text_ai)
    assert 'n0 -->|"SQL"| n1' in page.code.toPlainText()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash" and request["messages"][1]["content"] == preview
    assert "não existe na resposta" in page.notice.text() and not page.notice.isHidden()
    assert "Leia os avisos" in page.status.text()

    page.generate_from_text()
    page.description.setPlainText("outra coisa")  # a prévia velha não pode sair
    assert page.text_ai.send_now() is None
    fake_deepseek.reply = "não é json"
    page.generate_from_text()
    _send(loop, page.text_ai)
    assert "JSON" in page.text_ai.status.text() and page.text_ai.run_button.isEnabled()
    assert len(fake_deepseek.requests) == 2


def test_names_only_leave_after_preview_and_click(
    ai_page, fake_deepseek, tmp_path, monkeypatch, loop
):
    page = ai_page
    page.apply_params({"modo": "pasta-ia"})
    assert page.tabs.currentIndex() == 1
    page.generate_from_names()
    assert "leia os nomes" in page.names_ai.status.text()
    root = _project(tmp_path / "Cliente Sigiloso")
    _read(loop, page, root)
    assert "src/util/a.py" in _names(page) and not any(".env" in name for name in _names(page))
    _item(page, "outro/").setCheckState(Qt.CheckState.Unchecked)
    assert "outro/tmp1" not in _names(page)
    assert not _item(page, "outro/tmp1").flags() & Qt.ItemFlag.ItemIsEnabled
    page.generate_from_names()
    assert fake_deepseek.requests == []
    preview = page.names_ai.preview.toPlainText()
    instructions = page.names_ai.instructions.toPlainText()
    assert json.loads("\n".join(preview.splitlines()[1:-1])) == _names(page)

    fake_deepseek.reply = json.dumps(
        {
            "nodes": [
                {"id": "a", "label": "Código <b>", "nomes": ["src/", "inventado/"]},
                {"id": "b", "label": "Fila", "nomes": []},
            ],
            "edges": [{"from": "a", "to": "b"}],
        }
    )
    _send(loop, page.names_ai)
    assert len(fake_deepseek.requests) == 1
    messages = fake_deepseek.requests[0]["messages"]
    assert messages[1]["content"] == preview
    assert messages[0]["content"] == instructions
    for hidden in ("Sigiloso", "outro", str(root)):
        assert hidden not in str(messages)
    assert "Fila (suposição)" in page.code.toPlainText() and "<b>" not in page.code.toPlainText()
    assert "sem lugar no diagrama" in page.notice.text()
    report = page.report.toPlainText()
    assert "inventado/" in report and "importante.log" in report and not page.report.isHidden()

    target = tmp_path / "d.md"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    page.export()
    assert page.save.save() == target
    saved = target.read_text("utf-8")
    assert "### Conferência" in saved and "inventado/" in saved
    page.format.setCurrentIndex(1)
    page.export()
    assert "só vão no Markdown" in page.status.text()
    page.generate_from_folder()  # o diagrama local não herda avisos nem envia nada
    _wait(loop, page)
    assert page.notice.isHidden() and page.report.isHidden() and page.notes == ""
    assert len(fake_deepseek.requests) == 1


def test_any_change_withdraws_the_names_preview(ai_page, fake_deepseek, tmp_path, loop):
    page = ai_page
    root = _project(tmp_path / "p")
    for change, forgets in (
        (lambda: _item(page, "src/main.py").setCheckState(Qt.CheckState.Unchecked), False),
        (lambda: page.names_direction.setCurrentIndex(1), False),
        (page.names_ai.mask_box.toggle, False),
        (page.no_names.click, False),
        (lambda: page.names_depth.setValue(2), True),
        (lambda: page.names_extra.setText("docs/"), True),
        (page.names_files.toggle, True),
        (lambda: page.set_folder(tmp_path), True),
    ):
        _read(loop, page, root)
        page.generate_from_names()
        assert not page.names_ai.preview_box.isHidden()
        change()
        assert page.names_ai.send_now() is None
        assert (page.names is None) == forgets
        page.names_files.setChecked(True)
    page.set_folder(root)
    page.read_names()
    page.names_extra.setText("src/")  # a leitura das opções antigas chega tarde
    _wait(loop, page)
    assert page.names is None and not page._items() and page.read_button.isEnabled()
    assert fake_deepseek.requests == []


def test_preview_is_not_covered_by_the_buttons(ai_page, qtbot, tmp_path, loop):
    area = QScrollArea()
    qtbot.addWidget(area)
    area.setWidgetResizable(True)
    area.setWidget(ai_page)
    area.resize(700, 600)
    area.show()
    ai_page.tabs.setCurrentIndex(1)
    _read(loop, ai_page, _project(tmp_path / "p"))
    ai_page.generate_from_names()
    panel = ai_page.names_ai
    qtbot.waitUntil(lambda: panel.send_button.y() > panel.preview.geometry().bottom() > 100)
    area.takeWidget()


@pytest.mark.parametrize("with_ai", [False, True])
def test_slow_reading_can_be_cancelled(ai_page, tmp_path, monkeypatch, loop, with_ai):
    page = ai_page
    module = sys.modules[type(page).__module__]
    answered = threading.Event()  # o disco que não responde
    monkeypatch.setattr(module.scan, "_children", lambda *_: answered.wait(20) and [])
    page.set_folder(tmp_path)
    reading = page.names_reading if with_ai else page.folder_reading
    reading.slow.setInterval(10)
    (page.read_names if with_ai else page.generate_from_folder)()
    try:
        assert not reading.cancel_button.isHidden() and not reading.start_button.isEnabled()
        loop.run_until_complete(asyncio.sleep(0.05))
        reading.slow.timeout.emit()
        assert "demorando" in reading.status.text()
        reading.cancel_button.click()
        assert "cancelada" in reading.status.text() and reading.start_button.isEnabled()
    finally:
        answered.set()
    _wait(loop, page)  # a resposta atrasada não muda a tela
    assert "cancelada" in reading.status.text() and page.graph is None and page.names is None


def test_only_one_request_at_a_time(ai_page, fake_deepseek, tmp_path, loop):
    page = ai_page
    _read(loop, page, _project(tmp_path / "p"))
    page.description.setPlainText("algo")
    page.generate_from_text()
    page.generate_from_names()
    assert page.text_ai.send_now() is None  # a prévia da outra aba se fecha
    fake_deepseek.reply = json.dumps({"nodes": [{"id": "a", "nomes": ["src/"]}], "edges": []})
    task = page.names_ai.send_now()
    page.generate_from_text()
    assert page.text_ai.preview_box.isHidden() and "Espere" in page.text_ai.status.text()
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(asyncio.sleep(0))
    assert len(fake_deepseek.requests) == 1


def test_five_hundred_names_do_not_freeze_the_screen(ai_page, tmp_path, loop):
    page = ai_page
    for folder in range(20):
        (tmp_path / "p" / f"d{folder}").mkdir(parents=True)
        for file in range(30):
            (tmp_path / "p" / f"d{folder}" / f"{file}.txt").touch()
    _read(loop, page, tmp_path / "p")
    assert len(page._items()) == 499 and "A leitura parou" in page.names_status.text()
    start = time.perf_counter()
    page.no_names.click()
    page.all_names.click()
    _item(page, "d0/").setCheckState(Qt.CheckState.Unchecked)
    page.generate_from_names()
    assert time.perf_counter() - start < 2 and page.names_ai.preview.toPlainText()


def test_page_ai_without_key(qtbot, tool_context, tmp_path, loop):
    ctx = tool_context("project_diagram")
    page = ctx.app.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.description.setPlainText("algo")
    page.generate_from_text()
    _send(loop, page.text_ai)
    assert "chave" in page.text_ai.status.text()
    _read(loop, page, _project(tmp_path / "p"))
    assert _names(page)  # sem chave, ler e ver continuam funcionando
    page.shutdown()
