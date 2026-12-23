"""O serviço fora do Featherbox: contexto mínimo, dados em memória e rede de mentira."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.events import Event

from .. import logic
from ..service import PingService
from .test_logic import respond


class Context:
    def __init__(self, data=None, **settings) -> None:
        self.data = MemoryData() if data is None else data
        self.settings = SimpleNamespace(**settings)
        self.data_restored = Event()
        self.signal = None
        self.notes: list[str] = []
        self.changes = 0

    def run_async(self, coroutine) -> asyncio.Task:
        self.task = asyncio.create_task(coroutine)
        return self.task

    def confirm_change(self) -> None:
        self.changes += 1

    def notify(self, title: str, message: str) -> None:
        self.notes.append(message)

    def set_signal(self, level: str, text: str) -> None:
        self.signal = (level, text)

    def clear_signal(self) -> None:
        self.signal = None


@pytest.fixture
def ctx():
    return Context()


@pytest.fixture
def service(ctx):
    return PingService(ctx, transport=httpx.MockTransport(respond))


async def _until(condition) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


def test_cycle_without_the_app(ctx, service):
    async def scenario():
        service.set_active(True)  # sem endereços: não liga
        assert not service.is_active() and "endereço" in ctx.notes.pop()
        for host in ("ok.test", "erro.test", "fora.test"):
            service.add_target(host)
        service.set_active(True)
        assert service.is_active() and ctx.signal[0] == "busy"
        await _until(lambda: len(service.history) == 3)  # a primeira verificação é imediata
        assert ctx.signal == ("error", "Ping ligado: 2 sem resposta")
        await service.run_checks()
        assert service.history["https://ok.test"].uptime == 100
        assert service.history["https://erro.test"].last.status == 503
        assert service.next_run() is not None
        service.set_active(False)
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert ctx.signal is None and ctx.changes == 3
    assert sum("erro.test" in note for note in ctx.notes) == 1  # avisa só na transição


def test_interval_has_a_default(service):
    assert service.interval_minutes == logic.DEFAULT_INTERVAL_MINUTES == 10
    assert PingService(Context(ping_interval_minutes=3)).interval_minutes == 3


def test_removing_the_last_address_turns_it_off(ctx, service):
    async def scenario():
        service.add_target("ok.test")
        service.set_active(True)
        service.remove_target(service.targets()[0][0])
        assert not service.is_active() and service.targets() == []
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert ctx.signal is None


def test_shutdown_stops_the_schedule(ctx, service):
    async def scenario():
        service.add_target("ok.test")
        service.set_active(True)
        service.shutdown()
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert not service.is_active() and ctx.signal is None


def test_turning_off_cancels_the_check_in_progress(ctx, service):
    started = []

    async def never_answers(request):
        started.append(1)
        await asyncio.Event().wait()

    async def scenario():
        service.transport = httpx.MockTransport(never_answers)
        service.add_target("ok.test")
        service.set_active(True)
        await _until(lambda: started)
        service.set_active(False)
        await asyncio.wait([ctx.task], timeout=10)
        assert ctx.task.cancelled() and not service.history

    asyncio.run(scenario())


def test_restored_backup_drops_removed_addresses(ctx, service):
    seen = []
    service.changed.subscribe(lambda: seen.append(service.is_active()))

    async def scenario():
        service.add_target("ok.test")
        service.add_target("fora.test")
        service.set_active(True)
        await _until(lambda: len(service.history) == 2)
        assert ctx.signal[0] == "error"
        for item_id, url in service.targets():
            if "fora" in url:
                ctx.data.remove("alvos", item_id)
        seen.clear()
        ctx.data_restored.emit()
        assert list(service.history) == ["https://ok.test"]
        assert service.is_active() and ctx.signal == ("ok", "Ping ligado: 1 no ar") and seen

        ctx.data.remove("alvos", service.targets()[0][0])
        ctx.data_restored.emit()
        assert not service.is_active() and not service.history and ctx.signal is None
        assert seen[-1] is False
        await asyncio.sleep(0.01)

    asyncio.run(scenario())


def test_restored_backup_is_ignored_after_shutdown(ctx, service):
    seen = []
    service.changed.subscribe(lambda: seen.append(1))
    service.shutdown()
    ctx.data_restored.emit()
    assert not seen


def test_addresses_in_a_json_file_are_checked_again_when_read(tmp_path):
    data = JsonData(tmp_path / "ping.json")
    PingService(Context(data)).add_target("ok.test/saúde")
    for value in ("texto", {"url": 5}, {"url": "file:///c:/x"}, {"url": "http://u:p@x.test"}):
        data.add("alvos", value)
    reopened = PingService(Context(JsonData(data.path)))
    assert [url for _, url in reopened.targets()] == ["https://ok.test/saúde"]
