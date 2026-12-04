"""Observador mínimo, sem Qt.

Os ouvintes rodam na thread principal: se um evento for emitido por uma thread de trabalho, o
app (via set_dispatcher) o reencaminha para o loop principal.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from loguru import logger

_dispatcher: Callable[[Callable[[], None]], Any] | None = None


def set_dispatcher(dispatcher: Callable[[Callable[[], None]], Any] | None) -> None:
    global _dispatcher
    _dispatcher = dispatcher


class Event:
    def __init__(self) -> None:
        self._listeners: list[Callable[..., Any]] = []

    def subscribe(self, listener: Callable[..., Any]) -> Callable[[], None]:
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
                logger.exception("Falha em um ouvinte de evento")
