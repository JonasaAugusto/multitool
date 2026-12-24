"""Som do microfone pela API do Windows (winmm), sem pacote externo e sem Qt.

Nada aqui grava em disco nem em log, nem o nome do aparelho.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import c_int, c_size_t, c_uint16, c_uint32, c_void_p, c_wchar
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

SAMPLE_RATE = 16000
SAMPLE_BYTES = 2


class MicrophoneError(Exception):
    """O microfone não pôde ser usado. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class Device:
    id: int
    name: str  # o Windows corta em 31 letras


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
