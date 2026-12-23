"""Observador mínimo, sem Qt.

Os ouvintes rodam na thread principal quando há um despachante: se um evento for emitido por uma
thread de trabalho, ele é reencaminhado para o laço principal. O Featherbox define o dele ao
abrir; em outro projeto, use ``set_dispatcher(loop.call_soon_threadsafe)`` se for emitir eventos
de outras threads. Sem despachante, os ouvintes rodam na própria thread que emitiu.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

_log = logging.getLogger(__name__)
_dispatcher: Callable[[Callable[[], None]], Any] | None = None


def set_dispatcher(dispatcher: Callable[[Callable[[], None]], Any] | None) -> None:
    global _dispatcher
    _dispatcher = dispatcher


class Event:
    def __init__(self) -> None:
        self._listeners: list[Callable[..., Any]] = []

    def subscribe(self, listener: Callable[..., Any]) -> Callable[[], None]:
        """Devolve a função que cancela a inscrição."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def emit(self, *args: Any) -> None:
        if _dispatcher and threading.current_thread() is not threading.main_thread():
            _dispatcher(lambda: self._deliver(args))
        else:
            self._deliver(args)

    def _deliver(self, args: tuple) -> None:
        for listener in list(self._listeners):
            try:
                listener(*args)
            except Exception:
                _log.exception("Falha em um ouvinte de evento")
