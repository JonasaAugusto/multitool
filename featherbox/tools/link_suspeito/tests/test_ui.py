"""Tela: nada sai sem clique, e o que vem de fora aparece só como texto."""

import asyncio
import json
import socket

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QLabel, QPlainTextEdit, QTextBrowser, QWidget

from featherbox_kit.deepseek import DeepSeekClient
from featherbox_kit.qt.host import StandaloneContext

from .. import logic, ui

HOSTILE = "<b>x</b><img src='http://exemplo.top/a.png'>"
EML = (
    f"From: {HOSTILE} <a@exemplo.xyz>\r\nSubject: {HOSTILE}\r\n"
    "Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: text/html\r\n\r\n"
    "<p>Pague hoje, ana@casa.com</p><a href='http://exemplo.top/<b>?id=99'>www.banco.com.br</a>"
    f'\r\n--b\r\nContent-Disposition: attachment; filename="{HOSTILE.replace("/", "")}.pdf.exe"'
    "\r\n\r\nx\r\n--b--\r\n"
).encode()


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def wait(loop):
    return lambda task: loop.run_until_complete(asyncio.wait([task]))


@pytest.fixture
def make_page(qtbot, loop):
    contexts = []

    def build(client=None):
        context = StandaloneContext("link_suspeito", ai=client)
        contexts.append(context)
        page = ui.SuspectPage(context)
        qtbot.addWidget(page)
        page.resize(700, 900)
        return page

    yield build
    for context in contexts:
        loop.run_until_complete(context.cancel_tasks())
        context.close()


@pytest.fixture
def no_network(monkeypatch, loop):  # depois do laço, que cria os sockets dele
    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def eml(tmp_path):
    file = tmp_path / "golpe.eml"
    file.write_bytes(EML)
    return file


def shown(page: QWidget) -> str:
    found = []
    for widget in page.findChildren(QWidget):
        if isinstance(widget, QLabel | QAbstractButton):
            found.append(widget.text())
        elif isinstance(widget, QPlainTextEdit):
            found.append(widget.toPlainText())
    return "\n".join(found)


def test_link_is_analyzed_without_network(make_page, wait, no_network):
    page = make_page()
    page.link.setText("http://banco.com.br.exemplo.xyz/entrar")
    assert page.result_card.isHidden()
    wait(page.analyze_link())
    assert page.verdict.text() == logic.STRONG and page.verdict.property("level") == "error"
    assert page.findChild(QPlainTextEdit, "domain").toPlainText() == "exemplo.xyz"
    text = shown(page)
    assert "Grave: Endereço de outro site" in text and "http://" not in text
    assert "hxxp://banco.com.br.exemplo.xyz/entrar" in text


def test_nothing_found_is_warned_and_never_green(make_page, wait):
    page = make_page()
    page.link.setText("https://exemplo.com.br/")
    wait(page.analyze_link())
    assert page.verdict.text() == logic.NOTHING and page.verdict.property("level") != "ok"
    assert not page.advice.isHidden() and page.advice.property("level") == "warn"
    assert "NÃO significa que é seguro" in page.advice.text()


def test_hostile_email_is_only_text(make_page, wait, no_network, eml):
    page = make_page()
    wait(page.analyze_file(eml))
    text = shown(page)
    assert page.verdict.text() == logic.STRONG and "Pague hoje" not in text
    assert text.count("<b>x") >= 3 and "hxxp://exemplo.top/<b>?id=99" in text
    assert not page.findChildren(QTextBrowser)
    for widget in page.findChildren(QWidget):
        assert not widget.toolTip()
        if isinstance(widget, QLabel):
            assert widget.textFormat() == Qt.TextFormat.PlainText
            assert not widget.openExternalLinks()
        elif isinstance(widget, QPlainTextEdit):
            assert "<b>" not in widget.document().toHtml().partition("<body")[2]


def test_long_text_is_not_cut(make_page, wait):
    page = make_page()
    page.link.setText("https://exemplo.com/" + "a" * 170)
    wait(page.analyze_link())
    page.show()
    page.grab()
    for box in page.details.findChildren(QPlainTextEdit):
        assert box.verticalScrollBar().maximum() == 0
    assert page.minimumSizeHint().width() < 700


def test_old_result_does_not_stay_beside_another_link(make_page, wait, eml):
    page = make_page()
    page.link.setText("http://127.1/")
    wait(page.analyze_link())
    assert not page.result_card.isHidden()
    page.apply_params({"url": "https://exemplo.com", "outro": 1})
    assert page.link.text() == "https://exemplo.com"
    assert page.result_card.isHidden() and page.result is None
    wait(page.analyze_file(eml))
    assert page.link.text() == "" and page.result.kind == "email"
    late = page.analyze_file(eml)
    page.link.setText("a.com")
    wait(late)
    assert page.result is None and page.run_button.isEnabled()


def test_failures(make_page, wait, tmp_path, monkeypatch, caplog):
    page = make_page()
    wait(page.analyze_link())
    assert "Informe o endereço" in page.status.text()
    wait(page.analyze_file(tmp_path / "falta.eml"))
    assert page.status.text() == "Não foi possível ler o arquivo."

    def broken(text):
        raise RuntimeError(text)

    monkeypatch.setattr(logic, "analyze_link", broken)
    page.link.setText("segredo.com")
    wait(page.analyze_link())
    assert "Não foi possível concluir" in page.status.text() and page.run_button.isEnabled()
    assert "RuntimeError" in caplog.text and "segredo" not in caplog.text


@pytest.fixture
def ai(fake_deepseek):
    fake_deepseek.reply = json.dumps(
        {"nivel": 3, "motivos": ["Pede <b>pressa</b>"], "perguntas": ["A cobrança existe?"]}
    )
    return DeepSeekClient(lambda: "chave-de-teste", base_url=fake_deepseek.url)


def test_only_the_last_click_sends_and_exactly_the_text_in_the_box(
    make_page, wait, fake_deepseek, ai, eml
):
    page = make_page(ai)
    page.apply_params({"url": "https://exemplo.com/?id=998877"})
    wait(page.analyze_link())
    page.prepare_ai()
    page.drop.files_selected.emit([eml])  # o mesmo que soltar o arquivo
    wait(page._task)
    page.on_show()
    assert page.outgoing.isHidden() and page.ai.isHidden()
    page.prepare_button.click()
    assert not page.outgoing.isHidden() and "ana@casa" not in page.outgoing.toPlainText()
    page.outgoing.appendPlainText("acrescentei  isto\n")
    assert fake_deepseek.requests == []

    wait(page.ask_ai())
    (request,) = fake_deepseek.requests
    content = request["messages"][1]["content"]
    assert content.split("\n", 1)[1].rsplit("\n", 1)[0] == page.outgoing.toPlainText()
    assert page.verdict.text() == logic.STRONG and "Pede <b>pressa</b>" in page.opinion.text()
    assert page.opinion.textFormat() == Qt.TextFormat.PlainText


@pytest.mark.parametrize("secret", ["senha: Abc12345", "x eyJhbGciOi.eyJzdWIiOi.c2VjcmV0"])
def test_secret_in_the_box_is_not_sent(make_page, wait, fake_deepseek, ai, secret):
    page = make_page(ai)
    page.link.setText("a.com")
    wait(page.analyze_link())
    page.prepare_ai()
    page.outgoing.setPlainText(secret)
    page.ai.run_button.click()
    assert page.ai._task is None and fake_deepseek.requests == []
    assert "Nada foi enviado" in page.ai.status.text() and "Abc12345" not in page.ai.status.text()


def test_ai_that_vouches_for_the_link_changes_nothing(make_page, wait, fake_deepseek, ai):
    fake_deepseek.reply = json.dumps({"nivel": 0, "motivos": ["É seguro"], "perguntas": []})
    page = make_page(ai)
    page.link.setText("http://127.1/")
    wait(page.analyze_link())
    page.prepare_ai()
    wait(page.ask_ai())
    assert page.verdict.text() == logic.STRONG
    assert (
        "NÃO significa que é seguro" in page.opinion.text() and logic.STRONG in page.opinion.text()
    )
    assert "É seguro" not in page.opinion.text() and page.opinion.property("level") != "ok"


def test_local_result_stays_when_the_ai_fails(make_page, wait, fake_deepseek, ai):
    for client, status, reply, expected in (
        (None, 200, "{}", "IA"),
        (ai, 429, "{}", "Limite"),
        (ai, 200, "oi", "JSON"),
        (ai, 200, '{"nivel": 9, "motivos": []}', "formato inesperado"),
    ):
        fake_deepseek.status, fake_deepseek.reply = status, reply
        page = make_page(client)
        page.link.setText("http://127.1/")
        wait(page.analyze_link())
        page.prepare_ai()
        wait(page.ask_ai())
        assert expected in page.ai.status.text() and page.opinion.isHidden()
        assert not page.result_card.isHidden() and page.verdict.text() == logic.STRONG


def test_new_analysis_drops_the_pending_opinion(make_page, wait, loop, fake_deepseek, ai):
    page = make_page(ai)
    page.link.setText("http://127.1/")
    wait(page.analyze_link())
    page.prepare_ai()
    pending = page.ask_ai()
    page.link.setText("a.com")
    wait(pending)
    assert pending.cancelled() and page.opinion.isHidden() and page.ai.status.isHidden()
    wait(page.analyze_link())
    assert page.outgoing.toPlainText() == "" and page.ai.isHidden()
    page.prepare_ai()
    pending = page.ask_ai()
    page.shutdown()
    wait(pending)
    assert pending.cancelled()


def test_inside_the_app(qtbot, make_services, wait, fake_deepseek, ai, caplog):
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")
    ctx = services.tool_context("link_suspeito")
    page = ctx.app.registry.page_class("link_suspeito")(ctx)
    qtbot.addWidget(page)
    page.apply_params({"url": "http://banco.com.br.exemplo.xyz/entrar"})
    wait(page.analyze_link())
    page.prepare_ai()
    assert fake_deepseek.requests == []
    wait(page.ask_ai())
    assert [request["model"] for request in fake_deepseek.requests] == ["deepseek-flash"]
    assert "Pede" in page.opinion.text() and ctx.files.pending() == []
    assert "exemplo.xyz" not in caplog.text and "Pede" not in caplog.text
    page.shutdown()
