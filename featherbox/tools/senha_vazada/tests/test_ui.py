"""A rede é trocada por respostas prontas; as senhas são fictícias ou públicas."""

import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest

from .. import logic
from ..ui import LeakedPasswordPage

PASSWORD = "password"
SUFFIX = "1E4C9B93F3F0682250B6CF8331B7EE68FD8"
OTHER = "0" * 34 + "A"


@pytest.fixture
def ctx(tool_context):
    return tool_context("senha_vazada")


@pytest.fixture
def page(qtbot, ctx):
    page = LeakedPasswordPage(ctx)
    qtbot.addWidget(page)
    page.transport = httpx.MockTransport(lambda _: httpx.Response(200, text=f"{SUFFIX}:1234"))
    return page


async def settle(page) -> None:
    for _ in range(200):
        if page._task is None:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("a consulta não terminou")


@pytest.mark.parametrize(
    ("answer", "level", "words"),
    [
        (httpx.Response(200, text=f"{SUFFIX}:1234"), "error", ("vazada", "1.234 vezes")),
        (httpx.Response(200, text=f"{OTHER}:9"), "ok", ("Não encontrada", "não garante")),
        (httpx.Response(503), "warn", ("Não verificada", "503", "não quer dizer")),
        (httpx.Response(200, text="<html>"), "warn", ("Não verificada",)),
    ],
)
def test_three_states(page, ctx, answer, level, words):
    page.transport = httpx.MockTransport(lambda _: answer)

    async def scenario():
        page.field.setText(PASSWORD)
        page.start.click()
        assert page.field.text() == "" and not page.field.isUndoAvailable()
        assert not page.start.isEnabled() and page.stop.isEnabled()
        await settle(page)

    asyncio.run(scenario())
    assert page.status.property("level") == level
    assert all(word in page.status.text() for word in words)
    assert PASSWORD not in page.status.text()
    assert page.start.isEnabled() and not page.stop.isEnabled()
    assert ctx.files.pending() == []


def test_typing_another_password_forgets_the_previous_result(page, qtbot):
    page.status.show_message("Não encontrada", "ok")
    qtbot.keyClicks(page.field, "a")
    assert page.status.text() == ""


def test_empty_password_makes_no_request(page):
    page.start.click()
    assert page._task is None and page.status.text() == "Digite a senha."


@pytest.mark.parametrize("action", ["cancel", "shutdown"])
def test_stopping_during_the_check_drops_the_answer(page, caplog, action):
    ended = []

    async def slow(request):
        try:
            await asyncio.sleep(30)
        finally:
            ended.append(True)

    page.transport = httpx.MockTransport(slow)

    async def scenario():
        page.field.setText(PASSWORD)
        page.start.click()
        await asyncio.sleep(0.05)
        before = page.status.text()
        getattr(page, action)()
        after = page.status.text()
        await asyncio.sleep(0.05)
        assert page.status.text() == after
        if action == "shutdown":
            assert after == before
        else:
            assert "não foi verificada" in after and page.start.isEnabled()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert ended == [True] and page._task is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_answer_ready_at_the_moment_of_closing_is_ignored(page):
    calls = []

    def run_async(coroutine, on_done, on_error):
        coroutine.close()
        calls.append((on_done, on_error))
        return SimpleNamespace(cancel=lambda: None)

    page.ctx = SimpleNamespace(run_async=run_async)
    page.field.setText(PASSWORD)
    page.start.click()
    before = page.status.text()
    page.shutdown()
    on_done, on_error = calls[0]
    on_done(logic.Result(logic.State.NOT_FOUND))
    on_error(RuntimeError())
    assert page.status.text() == before


def test_unexpected_error_shows_and_logs_only_the_type(page, monkeypatch, caplog):
    async def broken(password, **_):
        raise RuntimeError(f"defeito com {password}")

    monkeypatch.setattr(logic, "check", broken)

    async def scenario():
        page.field.setText("segredo-ficticio-1")
        page.start.click()
        await settle(page)

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert "RuntimeError" in page.status.text() and page.status.property("level") == "warn"
    assert "segredo-ficticio-1" not in page.status.text() + caplog.text


def test_smart_search_never_receives_a_password(ctx):
    assert not ctx.manifest.params
