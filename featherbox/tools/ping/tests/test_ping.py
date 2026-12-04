import asyncio

import httpx
import pytest

from featherbox.tools.ping import logic
from featherbox.tools.ping.service import PingService


@pytest.mark.parametrize(
    "text,expected",
    [
        ("exemplo.com/saude", "https://exemplo.com/saude"),
        ("http://x.test:8080", "http://x.test:8080"),
    ],
)
def test_normalize(text, expected):
    assert logic.normalize_url(text) == expected


@pytest.mark.parametrize(
    "text", ["", "ftp://x.test", "https://", "a b", "http://u:p@x.test", "http://[x.test"]
)
def test_normalize_rejects(text):
    with pytest.raises(logic.UrlError):
        logic.normalize_url(text)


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
