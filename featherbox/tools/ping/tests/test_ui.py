import asyncio

import httpx
import pytest

from featherbox_kit.data import JsonData
from featherbox_kit.qt.host import StandaloneContext

from .. import logic
from ..service import PingService
from ..ui import PingPage


def test_targets_from_backup_are_revalidated(tool_context):
    """Registros vindos de um backup importado não são de confiança."""
    ctx = tool_context("ping")
    for value in (
        {"x": 1},
        "texto",
        ["url"],
        {"url": 5},
        {"url": "file:///c:/x"},
        {"url": "http://u:p@x.test"},
        {"url": "http://[x.test"},
        {"url": "https://ok.test"},
    ):
        ctx.data.add("alvos", value)
    assert [url for _, url in PingService(ctx).targets()] == ["https://ok.test"]


def _transport(request: httpx.Request) -> httpx.Response:
    if request.url.host == "fora.test":
        raise httpx.ConnectError("x", request=request)
    return httpx.Response(200 if request.url.host == "ok.test" else 503)


def test_service_cycle(tool_context):
    ctx = tool_context("ping")
    notes, confirmed = [], []
    ctx.app.hub.notification.subscribe(lambda t, m: notes.append(m))
    ctx.app.hub.config_confirmed.subscribe(lambda: confirmed.append(1))
    service = PingService(ctx, transport=httpx.MockTransport(_transport))

    async def scenario():
        service.set_active(True)  # sem alvos: não liga
        assert not service.is_active()
        for host in ("ok.test", "erro.test", "fora.test"):
            service.add_target(host)
        service.set_active(True)
        assert service.is_active() and "ping" in ctx.app.hub.signals
        await service.run_checks()
        for _ in range(100):  # deixa a execução imediata do agendador terminar
            await asyncio.sleep(0.01)
        assert ctx.app.hub.signals["ping"].level == "error"
        assert service.history["https://ok.test"].uptime == 100
        assert service.history["https://erro.test"].last.status == 503
        assert service.history["https://fora.test"].uptime == 0
        ctx.app.settings.update(ping_interval_minutes=3)
        service.on_settings_changed({"ping_interval_minutes"})
        assert service.next_run() is not None
        service.set_active(False)
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert not ctx.app.hub.signals
    assert len(confirmed) == 3
    assert sum("erro.test" in note for note in notes) == 1  # avisa só na transição


def test_targets_are_encrypted_and_removable(tool_context):
    ctx = tool_context("ping")
    service = PingService(ctx)
    service.add_target("segredo.interno.test")
    stored = ctx.app.db.execute("SELECT payload FROM tool_data")[0][0]
    assert "segredo" not in stored
    with pytest.raises(logic.UrlError):
        service.add_target("https://segredo.interno.test")
    service.remove_target(service.targets()[0][0])
    assert service.targets() == []


def test_page(qtbot, tool_context):
    ctx = tool_context("ping")
    page = ctx.app.registry.page_class("ping")(ctx)
    qtbot.addWidget(page)
    page.url.setText("ftp://errado")
    page._add()
    assert "http" in page.error.text()
    page.apply_params({"url": "ok.test"})
    page._add()
    assert page.table.rowCount() == 1


def test_closing_the_page_keeps_the_app_service_running(qtbot, tool_context):
    ctx = tool_context("ping")
    service = ctx.service()
    service.transport = httpx.MockTransport(_transport)

    async def scenario():
        page = PingPage(ctx)
        qtbot.addWidget(page)
        assert page.service is service
        service.add_target("ok.test")
        page._toggle()
        page.shutdown()
        assert service.is_active() and ctx.service() is service
        service.set_active(False)
        await asyncio.sleep(0.01)

    asyncio.run(scenario())


def test_restored_backup_turns_the_app_service_off(tool_context):
    ctx = tool_context("ping")
    service = ctx.service()
    service.transport = httpx.MockTransport(_transport)

    async def scenario():
        service.add_target("ok.test")
        service.set_active(True)
        ctx.data.remove("alvos", service.targets()[0][0])
        ctx.app.hub.data_restored.emit()
        assert not service.is_active() and not ctx.app.hub.signals
        await asyncio.sleep(0.01)

    asyncio.run(scenario())


def test_outside_the_app_the_page_owns_the_service(qtbot):
    ctx = StandaloneContext("ping")

    async def scenario():
        page = PingPage(ctx)
        qtbot.addWidget(page)
        page.service.transport = httpx.MockTransport(_transport)
        page.url.setText("ok.test")
        page._add()
        assert "10 min" in page.info.text()
        page._toggle()
        assert page.service.is_active() and ctx.signal is not None
        page.shutdown()
        assert not page.service.is_active() and ctx.signal is None
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    ctx.close()


def test_unreadable_data_file_is_reported_and_kept(qtbot, tmp_path):
    path = tmp_path / "ping.json"
    path.write_text("{quebrado", "utf-8")
    ctx = StandaloneContext("ping", data=JsonData(path))
    page = PingPage(ctx)
    qtbot.addWidget(page)
    assert "ilegível" in page.error.text()
    page.url.setText("ok.test")
    page._add()
    page._toggle()
    page._check_now()
    page._remove("x")
    assert "ilegível" in page.error.text() and page.url.text() == "ok.test"
    assert not page.service.is_active() and path.read_text("utf-8") == "{quebrado"
    page.shutdown()
    ctx.close()
