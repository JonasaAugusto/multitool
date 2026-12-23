"""Quando o cofre deve se bloquear sozinho. Sem Qt: a tela só pergunta de tempos em tempos."""

from __future__ import annotations

import ctypes
import functools
import sys
import time
from collections.abc import Callable
from typing import Any

MINUTES = (1, 2, 5, 10, 15, 30)
DEFAULT_MINUTES = 5

# learn.microsoft.com/windows/win32/api/wtsapi32/ns-wtsapi32-wtsinfoex_level1_w
_CURRENT_SESSION = 0xFFFFFFFF
_SESSION_INFO_EX = 25
_LEVEL = 0  # posição do nível, um DWORD
_FLAGS = 16  # 4 do nível, 4 de alinhamento, 4 do número da sessão e 4 do estado
_FLAGS_MEANING = {0: True, 1: False}  # os demais valores querem dizer "desconhecido"


def valid_minutes(value: Any) -> int:
    """O prazo guardado, ou o padrão se ele não for um dos oferecidos."""
    return value if type(value) is int and value in MINUTES else DEFAULT_MINUTES


@functools.cache
def _load_api() -> Any:
    # 0x800: só da pasta do sistema, nunca de uma DLL de mesmo nome deixada em outro lugar.
    api = ctypes.WinDLL("wtsapi32", winmode=0x800)
    api.WTSQuerySessionInformationW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    api.WTSQuerySessionInformationW.restype = ctypes.c_int
    api.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    api.WTSFreeMemory.restype = None
    return api


def windows_locked(api: Any = None) -> bool | None:
    """A sessão do Windows está bloqueada? None em outro sistema ou se não der para saber.

    ``api`` troca a biblioteca do Windows nos testes.
    """
    try:
        if api is None:
            if sys.platform != "win32":
                return None
            api = _load_api()
        buffer, size = ctypes.c_void_p(), ctypes.c_uint32()
        if not api.WTSQuerySessionInformationW(
            None, _CURRENT_SESSION, _SESSION_INFO_EX, ctypes.byref(buffer), ctypes.byref(size)
        ):
            return None
    except (OSError, AttributeError):
        return None
    if not buffer.value:
        return None
    try:
        if size.value < _FLAGS + 4:
            return None
        if ctypes.c_uint32.from_address(buffer.value + _LEVEL).value != 1:
            return None
        return _FLAGS_MEANING.get(ctypes.c_int32.from_address(buffer.value + _FLAGS).value)
    finally:
        api.WTSFreeMemory(buffer)


class AutoLock:
    """Conta o tempo sem uso. ``clock`` e ``session`` podem ser trocados nos testes.

    No Windows, ``time.monotonic`` continua contando com o computador suspenso: ao acordar, o
    prazo já venceu.
    """

    def __init__(
        self,
        minutes: int = DEFAULT_MINUTES,
        *,
        clock: Callable[[], float] = time.monotonic,
        session: Callable[[], bool | None] = windows_locked,
    ) -> None:
        self.minutes = minutes
        self._clock = clock
        self._session = session
        self._last = clock()

    def touch(self) -> None:
        """A pessoa usou o cofre: o prazo recomeça."""
        self._last = self._clock()

    def remaining(self) -> float:
        """Segundos até bloquear; 0 se o prazo venceu."""
        return max(0.0, self._last + self.minutes * 60 - self._clock())

    def should_lock(self) -> bool:
        # Sem saber da sessão (None), vale só o prazo.
        return self.remaining() == 0 or self._session() is True
