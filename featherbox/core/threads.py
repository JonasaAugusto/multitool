"""Execução de chamadas bloqueantes sem prender o encerramento do app."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any


async def run_in_daemon(function: Callable[..., Any], *args: Any) -> Any:
    """Como asyncio.to_thread, mas em thread daemon: uma rede travada não segura a saída."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    def settle(result: Any, error: BaseException | None) -> None:
        if future.done():
            return
        if error is None:
            future.set_result(result)
        else:
            future.set_exception(error)

    def work() -> None:
        try:
            result, error = function(*args), None
        except BaseException as failure:
            result, error = None, failure
        if not loop.is_closed():
            loop.call_soon_threadsafe(settle, result, error)

    threading.Thread(target=work, daemon=True).start()
    return await future
