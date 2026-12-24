import asyncio
import json
import multiprocessing
import threading
import time

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import tester
from .test_logic import PASSWORD, REPLY, SQL
from .test_tester import BAD, TRAP, alive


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
        ctx = services.tool_context("regex_sql_review")
        page = services.registry.page_class("regex_sql_review")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def send(loop, page):
    """Revisa, envia pela prévia e espera a conferência, como a pessoa faria."""
    page.review()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    settle(loop, page)


def settle(loop, page):
    async def wait():
        await asyncio.sleep(0)
        while page._stop is not None:
            await asyncio.sleep(0.01)

    loop.run_until_complete(asyncio.wait_for(wait(), 30))


def run_test(loop, page):
    page.test_button.click()
    settle(loop, page)


def regex_reply(new):
    return json.dumps({"tipo": "regex", "resumo": "ok", "versao_sugerida": new})


def cells(page):
    table = page.table
    return [[table.item(r, c).text() for c in range(3)] for r in range(table.rowCount())]


def test_page_uses_pro_model(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": "DELETE FROM pedidos", "tipo": "sql", "dialeto": "SQLite"})
    assert fake_deepseek.requests == []
    fake_deepseek.reply = REPLY
    send(loop, page)
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-v4-pro" and request["reasoning_effort"] == "high"
    assert "SQLite" in request["messages"][1]["content"]
    assert "sem WHERE" in page.output.toPlainText()
    assert page.suggestion.toPlainText().endswith(":id")
    assert "alta" in page.ai.status.text() and page.ai.run_button.isEnabled()
    assert len(fake_deepseek.requests) == 1
    assert "não foi testada" in page.verdict.text() and page.copy_suggestion.isEnabled()


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.code.setPlainText("a+")
    page.review()
    assert page.ai.send_now() is None and "chave" in page.ai.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize(
    "status,reply,expected",
    [(402, "", "Saldo"), (200, "{quebrado", "JSON"), (200, "{}", "formato esperado")],
)
def test_page_errors(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.code.setPlainText("a+")
    send(loop, page)
    assert expected in page.ai.status.text()
    assert not page.output.toPlainText() and page.ai.run_button.isEnabled()


# -- prévia ----------------------------------------------------------------------
@pytest.mark.parametrize("masked", [True, False])
def test_what_is_sent_equals_the_preview(loop, make_page, fake_deepseek, masked):
    page = make_page()
    page.apply_params({"texto": SQL, "tipo": "sql", "dialeto": "PostgreSQL"})
    page.context.setPlainText("contato bia@x.com.br\n\ttabela grande")
    page.sample.setPlainText("texto-de-teste")
    page.accept.setPlainText("exemplo-bom")
    page.reject.setPlainText("exemplo-ruim")
    page.ai.mask_box.setChecked(masked)
    fake_deepseek.reply = REPLY
    page.review()
    shown = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert fake_deepseek.requests == []
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    settle(loop, page)
    system, user = fake_deepseek.requests[0]["messages"]
    assert shown == (user["content"], system["content"])
    sent = json.dumps(fake_deepseek.requests[0], ensure_ascii=False)
    assert PASSWORD not in sent and ("bia@x.com.br" in sent) is not masked
    assert not any(text in sent for text in ("texto-de-teste", "exemplo-bom", "exemplo-ruim"))


def test_a_mask_that_hides_the_pattern_lets_the_person_choose(make_page, fake_deepseek):
    page = make_page()
    assert page.ai.mask_personal
    page.code.setPlainText("123.456.789-09|x")
    page.review()
    assert "[[CPF-" in page.ai.preview.toPlainText()
    status = page.ai.status
    assert "ponto sem escape" in status.text() and status.property("level") == "warn"
    page.ai.mask_box.setChecked(False)
    page.review()
    assert "123.456.789-09|x" in page.ai.preview.toPlainText() and not status.text()
    assert fake_deepseek.requests == []


def test_changing_the_input_closes_the_preview(make_page, fake_deepseek):
    page = make_page()
    page.code.setPlainText("a+")
    for change in (
        lambda: page.code.setPlainText("b+"),
        lambda: page.context.setPlainText("x"),
        lambda: page.dialect.setCurrentText("PCRE"),
        lambda: page.flags["i"].setChecked(True),
        lambda: page.ai.mask_box.setChecked(False),
        lambda: page.kind.setCurrentIndex(1),
    ):
        page.review()
        assert not page.ai.preview_box.isHidden()
        change()
        assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert fake_deepseek.requests == []


# -- teste no computador -----------------------------------------------------------
def test_local_test_needs_no_key_and_no_ai(loop, make_page, fake_deepseek):
    page = make_page(key="")
    page.code.setPlainText(r"([a-z])-(?P<ano>\d+)" + "\n")
    page.flags["i"].setChecked(True)
    page.sample.setPlainText("A-2025\nb-2026")
    page.accept.setPlainText("c-1\nxyz")
    run_test(loop, page)
    assert cells(page) == [
        ["0–6", "A-2025", "1=A  2=2025  ano=2025"],
        ["7–13", "b-2026", "1=b  2=2026  ano=2026"],
    ]
    text = page.test_status.text()
    assert "2 casamento(s)" in text and "passou em 1 de 2" in text and "“xyz”" in text
    assert "motor do Python" in page.engine.text() and not page.engine.isHidden()
    assert fake_deepseek.requests == []
    page.dialect.setCurrentText("Python (re)")
    assert page.table.isHidden() and not page.test_status.text()
    run_test(loop, page)
    assert page.engine.isHidden()


def test_invalid_regex_and_nothing_to_test(loop, make_page):
    page = make_page()
    page.code.setPlainText("(")
    page.test()
    assert page.task is None and "Escreva" in page.test_status.text()
    page.sample.setPlainText("a")
    run_test(loop, page)
    assert "não é válida" in page.test_status.text() and page.test_button.isEnabled()


def start_catastrophe(loop, page):
    """Começa o teste que não termina e devolve o processo dele."""
    page.code.setPlainText(BAD)
    page.sample.setPlainText(TRAP)
    page.test_button.click()

    async def child():
        while not multiprocessing.active_children():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.5)
        return multiprocessing.active_children()[0].pid

    pid = loop.run_until_complete(asyncio.wait_for(child(), 20))
    assert alive(pid)
    return pid


def wait_death(pid):
    limit = time.monotonic() + 3
    while alive(pid) and time.monotonic() < limit:
        time.sleep(0.02)
    assert not alive(pid)


def test_the_worst_regex_never_runs_in_the_screen(loop, make_page, monkeypatch):
    """Fora do processo da tela e com a espera em outra thread; medir pausas falharia em máquina
    ocupada."""
    page = make_page()
    page.code.setPlainText(BAD)
    page.sample.setPlainText(TRAP)
    threads, real = [], tester.run_process

    def watched(*args, **options):
        threads.append(threading.current_thread())
        return real(*args, **options)

    def here(*_args):
        raise AssertionError("a regex rodou no processo da tela")

    monkeypatch.setattr(tester, "run_process", watched)
    monkeypatch.setattr(tester, "_find", here)  # o processo filho importa o módulo sem a troca
    page.test_button.click()
    assert page.stop_button.isEnabled() and not page.test_button.isEnabled()
    settle(loop, page)
    assert "passou de 2 segundos" in page.test_status.text()
    assert len(threads) == 1 and threading.main_thread() not in threads
    assert not multiprocessing.active_children()


def test_stop_kills_the_process(loop, make_page):
    page = make_page()
    pid = start_catastrophe(loop, page)
    page.stop_button.click()
    assert "interrompido" in page.test_status.text() and page.test_button.isEnabled()
    wait_death(pid)
    loop.run_until_complete(asyncio.wait([page.task]))
    assert "interrompido" in page.test_status.text()


def test_closing_or_editing_kills_the_process(loop, make_page):
    for leave in (
        lambda page: page.shutdown(),
        lambda page: page.code.setPlainText("a"),
        lambda page: page.kind.setCurrentIndex(page.kind.findData("sql")),
    ):
        page = make_page()
        pid = start_catastrophe(loop, page)
        leave(page)
        wait_death(pid)


def test_sql_hides_the_tester(make_page):
    page = make_page()
    assert not page.test_card.isHidden()
    page.apply_params({"tipo": "sql"})
    assert page.test_card.isHidden()
    page.apply_params({"tipo": "regex"})
    assert not page.test_card.isHidden()


# -- sugestão conferida --------------------------------------------------------------
def test_suggestion_is_good_only_if_the_examples_pass(loop, make_page, fake_deepseek, monkeypatch):
    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)

    monkeypatch.setattr(QGuiApplication, "clipboard", lambda: Clipboard)
    page = make_page()
    page.apply_params({"texto": r"\d+", "tipo": "regex", "dialeto": "Python (re)"})
    page.accept.setPlainText("12\n345")
    page.reject.setPlainText("1")
    fake_deepseek.reply = regex_reply(r"\d{3}")
    send(loop, page)
    assert "falhou em 1 de 3" in page.verdict.text() and "“12”" in page.verdict.text()
    assert page.verdict.property("level") == "error" and not page.copy_suggestion.isEnabled()
    page.copy_suggestion.click()
    assert copied == []

    page.accept.setPlainText("345")
    assert "mudaram" in page.verdict.text() and not page.copy_suggestion.isEnabled()
    page.check_button.click()
    settle(loop, page)
    assert "passou nos 2" in page.verdict.text() and page.verdict.property("level") == "ok"
    page.copy_suggestion.click()
    assert copied == [r"\d{3}"] and len(fake_deepseek.requests) == 1


def test_difference_comes_before_the_copy(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": r"\d+", "tipo": "regex"})
    page.sample.setPlainText("1 22")
    fake_deepseek.reply = regex_reply(r"\d{2,}")
    send(loop, page)
    assert "A menos (1): “1”" in page.verdict.text()
    assert page.verdict.property("level") == "warn" and page.copy_suggestion.isEnabled()
    page.show()
    QApplication.processEvents()
    assert page.verdict.geometry().bottom() < page.copy_suggestion.geometry().top()


def test_suggestion_that_hangs_or_is_broken_is_not_offered(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": "a+$", "tipo": "regex"})
    page.sample.setPlainText(TRAP)
    for new, expected in ((BAD, "retrocesso"), ("(", "não é válida")):
        fake_deepseek.reply = regex_reply(new)
        send(loop, page)
        assert expected in page.verdict.text() and not page.copy_suggestion.isEnabled()


def test_review_replaces_a_running_test(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = regex_reply("a")
    page.code.setPlainText(BAD)
    page.review()
    page.sample.setPlainText(TRAP)
    page.test_button.click()
    assert page.ai.send_now() is not None  # testar não fecha a prévia
    loop.run_until_complete(asyncio.wait([page.ai._task]))
    settle(loop, page)
    assert page.test_status.text() == "Interrompido." or "passou de 2" in page.test_status.text()
    assert "A original trava" in page.verdict.text()


def test_no_thread_is_left_waiting(loop, make_page):
    page = make_page()
    page.code.setPlainText("a")
    page.sample.setPlainText("a")
    run_test(loop, page)
    for thread in threading.enumerate():
        if isinstance(thread, threading.Timer):  # cancelado: só falta a thread terminar
            thread.join(timeout=2)
            assert not thread.is_alive()
