"""Painel de IA do kit, com uma IA de mentira."""

from __future__ import annotations

import asyncio
import logging

import pytest
from PySide6.QtWidgets import QLabel

from featherbox_kit.ai import AIConnectionError, Usage
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.host import StandaloneContext

PRIVACY = "O texto é enviado à IA de teste e sai deste computador."


@pytest.fixture
def loop():
    result = asyncio.new_event_loop()
    asyncio.set_event_loop(result)
    yield result
    asyncio.set_event_loop(None)
    result.close()


@pytest.fixture
def context():
    result = StandaloneContext("exemplo")
    yield result
    result.close()


@pytest.fixture
def panel(qtbot, context, loop):
    result = AIPanel(context, PRIVACY, "Enviar")
    qtbot.addWidget(result)
    return result


def settle(loop, task):
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(asyncio.sleep(0))  # retornos da tarefa


def answer(value="resposta"):
    async def reply():
        return value

    return reply


def failure(error):
    async def reply():
        raise error

    return reply


async def forever():
    await asyncio.Event().wait()


def idle(panel):
    return panel.run_button.isEnabled() and panel.cancel_button.isHidden()


def test_starts_idle_with_the_privacy_notice(panel):
    texts = [label.text() for label in panel.findChildren(QLabel) if not label.isHidden()]
    assert texts == [PRIVACY]
    assert idle(panel) and panel.run_button.text() == "Enviar"


def test_success(panel, loop):
    calls, results = [], []

    def factory():
        calls.append(1)
        return answer()()

    task = panel.start(factory, results.append)
    assert not calls and not panel.run_button.isEnabled() and not panel.cancel_button.isHidden()
    assert panel.status.text() == "Enviando à DeepSeek…"
    assert panel.start(factory, results.append) is None
    settle(loop, task)
    assert results == ["resposta"] and calls == [1] and idle(panel)
    assert panel.status.isHidden()


def test_result_message_is_kept(panel, loop):
    show = lambda text: panel.status.show_message(text, "ok")  # noqa: E731
    settle(loop, panel.start(answer("Concluído."), show, waiting="Aguarde"))
    assert panel.status.text() == "Concluído."


def test_cancel(panel, loop):
    results, errors, stopped = [], [], []

    async def slow():
        try:
            await forever()
        finally:
            stopped.append(1)

    task = panel.start(slow, results.append, errors.append)
    loop.run_until_complete(asyncio.sleep(0))
    panel.cancel_button.click()
    assert idle(panel) and panel.status.property("level") == ""
    assert "Cancelado" in panel.status.text()
    settle(loop, task)
    assert task.cancelled() and stopped and not results and not errors
    assert "Cancelado" in panel.status.text()


def test_late_result_does_not_disturb_the_next_request(panel, loop):
    async def stubborn():
        try:
            await forever()
        except asyncio.CancelledError:
            return "antigo"

    results = []
    old = panel.start(stubborn, results.append)
    loop.run_until_complete(asyncio.sleep(0))
    panel.cancel()
    new = panel.start(forever, results.append)
    settle(loop, old)
    assert not results and not panel.run_button.isEnabled()
    panel.cancel()
    settle(loop, new)


def test_cancelled_from_outside(panel, context, loop):
    panel.start(forever, pytest.fail)
    loop.run_until_complete(context.cancel_tasks())
    loop.run_until_complete(asyncio.sleep(0))
    assert idle(panel)


def test_ai_error_shows_its_message(panel, loop, caplog):
    error, errors = AIConnectionError("Sem conexão."), []
    settle(loop, panel.start(failure(error), pytest.fail, errors.append))
    assert panel.status.text() == "Sem conexão." and panel.status.property("level") == "error"
    assert errors == [error] and idle(panel) and not caplog.records


def test_missing_ai_is_shown(panel, context, loop):
    settle(loop, panel.start(lambda: context.ai.chat([]), pytest.fail))
    assert "Nenhuma IA configurada" in panel.status.text() and idle(panel)


def test_other_error_is_generic_and_logged_without_content(panel, loop, caplog):
    with caplog.at_level(logging.ERROR):
        settle(loop, panel.start(failure(ValueError("texto do usuário")), pytest.fail))
    assert panel.status.text() == "Não foi possível concluir." and idle(panel)
    assert "ValueError" in caplog.text and "texto do usuário" not in caplog.text


def test_shutdown_cancels_and_leaves_the_widgets_alone(panel, loop):
    task = panel.start(forever, pytest.fail, pytest.fail)
    loop.run_until_complete(asyncio.sleep(0))
    panel.shutdown()
    settle(loop, task)
    assert task.cancelled() and not panel.run_button.isEnabled()
    panel.shutdown()


def test_usage(panel, loop):
    panel.show_usage(Usage(1200, 34, 1234))
    assert panel.usage.text() == "Tokens usados: entrada 1.200, saída 34, total 1.234"
    assert not panel.usage.isHidden()
    task = panel.start(answer(), lambda _: None)
    assert panel.usage.isHidden()  # o número era do pedido anterior
    settle(loop, task)


def test_usage_shows_only_what_was_informed(panel):
    panel.show_usage(Usage(total_tokens=7))
    assert panel.usage.text() == "Tokens usados: total 7"
    for nothing in (Usage(), None):
        panel.show_usage(nothing)
        assert panel.usage.isHidden() and panel.usage.text() == ""
