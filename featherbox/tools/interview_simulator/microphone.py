"""Som do microfone pela API do Windows (winmm), sem pacote externo e sem Qt.

Nada aqui grava em disco nem em log, nem o nome do aparelho.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import c_int, c_size_t, c_uint16, c_uint32, c_void_p, c_wchar
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

SAMPLE_RATE = 16000
SAMPLE_BYTES = 2
BLOCKS = 8
BLOCK_BYTES = 1024 * SAMPLE_BYTES  # 64 ms; os oito guardam meio segundo se quem lê se atrasar
LOST_AFTER = 2.0  # segundos sem som nenhum: o aparelho foi desligado ou trocado

_DEFAULT = 0xFFFFFFFF  # WAVE_MAPPER: o microfone padrão do Windows
_CALLBACK_EVENT = 0x50000  # aviso por evento; uma função de retorno rodaria em thread do sistema
_DONE = 1  # WHDR_DONE
_SIGNALED = 0
_GONE = (2, 5, 6)  # aparelho que não existe mais: não há o que fechar
_CLOSE_TRIES = 3
_STUCK: list[Any] = []  # memória que o Windows ainda pode usar, se o fechamento falhar


class MicrophoneError(Exception):
    """O microfone não pôde ser usado. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class Device:
    id: int
    name: str  # o Windows corta em 31 letras


_MESSAGES = {
    2: "O microfone não está mais conectado. Conecte-o ou escolha outro.",
    4: "O microfone está em uso por outro programa. Feche o outro programa e tente de novo.",
    5: "O microfone foi desconectado. Conecte-o e tente de novo.",
    6: "O microfone não está mais conectado. Conecte-o ou escolha outro.",
    7: "Faltou memória para usar o microfone. Feche outros programas e tente de novo.",
    32: "Este microfone não grava no formato necessário. Escolha outro.",
}
# O Windows não tem um código só para falta de permissão: recusa com um erro genérico.
_REFUSED = (
    "O Windows não deixou usar o microfone. Pode faltar permissão: nos ajustes de privacidade do "
    "Windows, em Microfone, libere o acesso e também o de aplicativos da área de trabalho. "
    "Depois, tente de novo."
)


def _explain(code: int) -> str:
    return _MESSAGES.get(code, f"{_REFUSED} (código {code})")


# -- API do Windows ------------------------------------------------------------
class _Format(ctypes.Structure):  # WAVEFORMATEX
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [
        ("tag", c_uint16),
        ("channels", c_uint16),
        ("samples_per_second", c_uint32),
        ("bytes_per_second", c_uint32),
        ("block_align", c_uint16),
        ("bits", c_uint16),
        ("extra", c_uint16),
    ]


class _Capabilities(ctypes.Structure):  # WAVEINCAPSW
    _fields_ = [
        ("manufacturer", c_uint16),
        ("product", c_uint16),
        ("version", c_uint32),
        ("name", c_wchar * 32),
        ("formats", c_uint32),
        ("channels", c_uint16),
        ("reserved", c_uint16),
    ]


class _Header(ctypes.Structure):  # WAVEHDR
    _fields_ = [
        ("data", c_void_p),
        ("size", c_uint32),
        ("recorded", c_uint32),
        ("user", c_size_t),
        ("flags", c_uint32),
        ("loops", c_uint32),
        ("next", c_void_p),
        ("reserved", c_size_t),
    ]


_SIGNATURES = {
    "winmm": {
        "waveInGetNumDevs": (c_uint32,),
        "waveInGetDevCapsW": (c_uint32, c_size_t, c_void_p, c_uint32),
        "waveInOpen": (c_uint32, c_void_p, c_uint32, c_void_p, c_void_p, c_void_p, c_uint32),
        "waveInPrepareHeader": (c_uint32, c_void_p, c_void_p, c_uint32),
        "waveInAddBuffer": (c_uint32, c_void_p, c_void_p, c_uint32),
        "waveInStart": (c_uint32, c_void_p),
        "waveInStop": (c_uint32, c_void_p),
        "waveInReset": (c_uint32, c_void_p),
        "waveInUnprepareHeader": (c_uint32, c_void_p, c_void_p, c_uint32),
        "waveInClose": (c_uint32, c_void_p),
    },
    "kernel32": {
        "CreateEventW": (c_void_p, c_void_p, c_int, c_int, c_void_p),
        "SetEvent": (c_int, c_void_p),
        "WaitForSingleObject": (c_uint32, c_void_p, c_uint32),
        "CloseHandle": (c_int, c_void_p),
    },
}


def _windows_api() -> SimpleNamespace:
    if sys.platform != "win32":
        raise MicrophoneError("Gravar do microfone funciona só no Windows.")
    api = SimpleNamespace()
    for library, functions in _SIGNATURES.items():
        loaded = ctypes.WinDLL(library)
        for name, (result, *arguments) in functions.items():
            function = getattr(loaded, name)
            function.restype, function.argtypes = result, arguments
            setattr(api, name, function)
    return api


def devices(api: Any = None) -> list[Device]:
    """Microfones ligados agora. Só consulta: não abre nenhum."""
    api = api or _windows_api()
    found = []
    for number in range(api.waveInGetNumDevs()):
        capabilities = _Capabilities()
        size = ctypes.sizeof(capabilities)
        # Um aparelho retirado durante a listagem só fica de fora.
        if api.waveInGetDevCapsW(number, ctypes.byref(capabilities), size) == 0:
            found.append(Device(number, capabilities.name.strip() or f"Microfone {number + 1}"))
    return found


class Microphone:
    """O microfone aberto, de preferência com ``with``. Abrir é ação explícita de quem chama.

    Entrega som de 16 kHz, mono, 16 bits. Qualquer erro fecha o aparelho; ``close`` pode ser
    chamado de outra thread e mais de uma vez.

    Prefira passar o ``Device`` ao número: os números mudam quando um aparelho é ligado ou
    retirado, e assim outro microfone nunca é aberto no lugar do escolhido.
    """

    def __init__(self, device: Device | int | None = None, *, api: Any = None) -> None:
        self._reading = threading.RLock()  # quem lê ou fecha usa os blocos sozinho
        self._event_guard = threading.Lock()
        self._event = None
        self._handle = c_void_p()
        self._blocks: list[tuple[_Header, Any]] = []
        self._next = 0
        self._quiet = 0.0
        self._closing = False
        self._api = api or _windows_api()
        number = self._find(device)
        try:
            self._open(number)
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> Microphone:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __del__(self) -> None:
        # Só uma rede de segurança, para quem esqueceu o with.
        if getattr(self, "_event", None):
            self.close()

    def _find(self, device: Device | int | None) -> int:
        found = devices(self._api)
        if not found:
            raise MicrophoneError("Nenhum microfone encontrado. Conecte um e tente de novo.")
        if device is None:
            return _DEFAULT
        if isinstance(device, int):
            return device
        if device in found:
            return device.id
        same_name = [other.id for other in found if other.name == device.name]
        if len(same_name) != 1:
            raise MicrophoneError(_MESSAGES[2])
        return same_name[0]

    def _open(self, number: int) -> None:
        api = self._api
        self._event = api.CreateEventW(None, 0, 0, None)
        if not self._event:
            raise MicrophoneError(_MESSAGES[7])
        rate = SAMPLE_RATE * SAMPLE_BYTES
        sound = _Format(1, 1, SAMPLE_RATE, rate, SAMPLE_BYTES, SAMPLE_BYTES * 8, 0)
        self._check(
            api.waveInOpen(
                ctypes.byref(self._handle),
                number,
                ctypes.byref(sound),
                self._event,
                None,
                _CALLBACK_EVENT,
            )
        )
        for _ in range(BLOCKS):
            memory = ctypes.create_string_buffer(BLOCK_BYTES)
            header = _Header(data=ctypes.addressof(memory), size=BLOCK_BYTES)
            self._check(api.waveInPrepareHeader(self._handle, *_reference(header)))
            # A referência fica até o fechamento: o Windows escreve nesta memória.
            self._blocks.append((header, memory))
            self._check(api.waveInAddBuffer(self._handle, *_reference(header)))
        self._check(api.waveInStart(self._handle))

    @staticmethod
    def _check(code: int) -> None:
        if code:
            raise MicrophoneError(_explain(code))

    def read(self, timeout: float = 1.0) -> bytes:
        """O próximo bloco de som, ou vazio se nada chegou em ``timeout`` segundos.

        Sem som nenhum por ``LOST_AFTER`` segundos, fecha o aparelho e levanta MicrophoneError.
        """
        with self._reading:
            try:
                return self._read(timeout)
            except BaseException:
                self.close()
                raise

    def _read(self, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        while True:
            if self._closing:
                raise MicrophoneError("O microfone foi fechado.")
            header, memory = self._blocks[self._next]
            if header.flags & _DONE:
                sound = memory.raw[: header.recorded]
                header.recorded = 0
                header.flags &= ~_DONE
                self._check(self._api.waveInAddBuffer(self._handle, *_reference(header)))
                self._next = (self._next + 1) % BLOCKS
                if sound:
                    self._quiet = 0.0
                    return sound
                continue
            left = max(0.0, deadline - time.monotonic())
            waited = self._api.WaitForSingleObject(self._event, int(left * 1000) + 1)
            if waited == _SIGNALED and time.monotonic() < deadline:
                continue
            if header.flags & _DONE:  # chegou no último instante
                continue
            self._quiet += timeout
            if self._quiet >= LOST_AFTER:
                raise MicrophoneError(
                    "O microfone parou de enviar som. Ele pode ter sido desconectado ou trocado."
                )
            return b""

    def close(self) -> None:
        """Desliga o microfone. Só levanta MicrophoneError se o Windows não confirmar."""
        self._closing = True
        with self._event_guard:
            if self._event:
                self._api.SetEvent(self._event)  # acorda quem estiver esperando som
        with self._reading:
            if self._handle:
                self._release()
            with self._event_guard:
                event, self._event = self._event, None
                if event:
                    self._api.CloseHandle(event)

    def _release(self) -> None:
        api = self._api
        api.waveInStop(self._handle)
        for _ in range(_CLOSE_TRIES):
            api.waveInReset(self._handle)
            for header, _memory in self._blocks:
                api.waveInUnprepareHeader(self._handle, *_reference(header))
            code = api.waveInClose(self._handle)
            if code == 0 or code in _GONE:
                self._handle = c_void_p()
                self._blocks = []
                return
            time.sleep(0.05)
        _STUCK.append(self._blocks)
        raise MicrophoneError(
            "O Windows não confirmou que o microfone foi desligado. Feche este programa para "
            f"garantir (código {code})."
        )


def _reference(header: _Header) -> tuple[Any, int]:
    return ctypes.byref(header), ctypes.sizeof(header)
