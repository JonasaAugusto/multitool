"""Serviço em segundo plano do ping: continua rodando com a janela fechada na bandeja.

Sem Qt: ``ctx`` é o contexto do Featherbox, o ``StandaloneContext`` do kit ou qualquer objeto com
``data``, ``settings``, ``data_restored``, ``run_async``, ``confirm_change``, ``notify``,
``set_signal`` e ``clear_signal``. Ligar exige um laço asyncio em execução.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from featherbox_kit.events import Event
from featherbox_kit.service import ToolService

from . import logic

_TARGETS = "alvos"
_JOB = "ping"


class PingService(ToolService):
    def __init__(self, ctx, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(ctx)
        self.changed = Event()  # emit()
        self.history: dict[str, logic.History] = {}
        self.transport = transport
        self._scheduler: AsyncIOScheduler | None = None
        self._check: asyncio.Task | None = None
        self._running: asyncio.Lock | None = None
        self._unsubscribe = ctx.data_restored.subscribe(self._data_restored)

    # -- alvos --------------------------------------------------------------
    def targets(self) -> list[tuple[str, str]]:
        found = []
        for item_id, value in self.ctx.data.items(_TARGETS):
            try:  # o registro pode ter vindo de um backup importado: valida de novo
                found.append((item_id, logic.normalize_url(value["url"])))
            except (AttributeError, KeyError, TypeError, logic.UrlError):
                continue
        return found

    def add_target(self, text: str) -> str:
        url = logic.normalize_url(text)
        if url in (existing for _, existing in self.targets()):
            raise logic.UrlError("Esse endereço já está na lista.")
        self.ctx.data.add(_TARGETS, {"url": url})
        self.ctx.confirm_change()
        self.changed.emit()
        return url

    def remove_target(self, item_id: str) -> None:
        for existing_id, url in self.targets():
            if existing_id == item_id:
                self.history.pop(url, None)
        self.ctx.data.remove(_TARGETS, item_id)
        self.ctx.confirm_change()
        if self.is_active() and not self.targets():
            self.set_active(False)
        else:
            self._update_signal()
            self.changed.emit()

    def _data_restored(self) -> None:
        """Um backup trocou os endereços: esquece os que sumiram e para se não sobrou nenhum."""
        current = {url for _, url in self.targets()}
        for url in self.history.keys() - current:
            del self.history[url]
        if self.is_active() and not current:
            self.set_active(False)
        else:
            self._update_signal()
            self.changed.emit()

    # -- liga/desliga -------------------------------------------------------
    def is_active(self) -> bool:
        return self._scheduler is not None

    def set_active(self, active: bool) -> None:
        if active == self.is_active():
            return
        if active:
            if not self.targets():
                self.ctx.notify("Ping", "Adicione pelo menos um endereço antes de ligar.")
                self.changed.emit()
                return
            self.history.clear()
            self._scheduler = AsyncIOScheduler(event_loop=asyncio.get_event_loop())
            self._scheduler.add_job(
                self._start_check,
                "interval",
                minutes=self.interval_minutes,
                id=_JOB,
                next_run_time=datetime.now().astimezone(),
                coalesce=True,
                max_instances=1,
                misfire_grace_time=None,
            )
            self._scheduler.start()
            self.ctx.set_signal("busy", "Ping ligado: verificando…")
        else:
            self._stop_scheduler()
            self.ctx.clear_signal()
        self.changed.emit()

    @property
    def interval_minutes(self) -> int:
        # Fora do Featherbox a preferência pode faltar.
        return getattr(self.ctx.settings, "ping_interval_minutes", logic.DEFAULT_INTERVAL_MINUTES)

    def next_run(self) -> datetime | None:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job(_JOB)
        return job.next_run_time if job else None

    def on_settings_changed(self, keys: set[str]) -> None:
        if "ping_interval_minutes" in keys and self._scheduler is not None:
            self._scheduler.reschedule_job(_JOB, trigger="interval", minutes=self.interval_minutes)
            self.changed.emit()

    # -- verificação --------------------------------------------------------
    async def _start_check(self) -> None:
        # A tarefa é do contexto, e não do agendador, para quem encerra poder esperar por ela.
        self._check = self.ctx.run_async(self.run_checks())

    async def run_checks(self) -> None:
        if self._running is None:
            self._running = asyncio.Lock()
        if self._running.locked():
            return
        async with self._running:
            targets = [url for _, url in self.targets()]
            if not targets:
                return
            async with logic.open_client(self.transport) as client:
                results = await logic.check_all(targets, client)
            current = {url for _, url in self.targets()}
            for url, result in results:
                if url not in current:
                    continue
                history = self.history.setdefault(url, logic.History())
                was_ok = history.last is None or history.last.ok
                history.add(result)
                if was_ok and not result.ok:
                    self.ctx.notify("Ping: serviço sem resposta", f"{url}\n{result.detail}")
            self._update_signal()
            self.changed.emit()

    def _update_signal(self) -> None:
        if not self.is_active():
            return
        latest = [h.last for h in self.history.values() if h.last]
        failing = sum(not r.ok for r in latest)
        if failing:
            self.ctx.set_signal("error", f"Ping ligado: {failing} sem resposta")
        else:
            self.ctx.set_signal("ok", f"Ping ligado: {len(latest)} no ar")

    def _stop_scheduler(self) -> None:
        if self._scheduler is not None:
            scheduler, self._scheduler = self._scheduler, None
            scheduler.shutdown(wait=False)
        if self._check is not None:
            self._check.cancel()
            self._check = None

    def shutdown(self) -> None:
        self._unsubscribe()
        self._stop_scheduler()
        self.ctx.clear_signal()
