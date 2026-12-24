"""Tudo com um Windows de mentira: nenhum teste lista nem abre um microfone de verdade."""

import ctypes
import sys

import pytest

from .. import microphone
from ..microphone import Device, MicrophoneError, devices


class FakeWindows:
    """As funções do Windows que o módulo usa. ``fail`` diz qual falha e com que código."""

    def __init__(self, names=("Microfone de teste",), *, fail=None):
        self.names = list(names)
        self.fail = fail or {}
        self.calls = []

    def _answer(self, name):
        self.calls.append(name)
        return self.fail.get(name, 0)

    def waveInGetNumDevs(self):
        return len(self.names)

    def waveInGetDevCapsW(self, number, capabilities, size):
        assert size == 80
        if self.names[number] is None:  # retirado no meio da listagem
            return 2
        capabilities._obj.name = self.names[number][:31]
        return 0


def test_structures_have_the_size_windows_expects():
    assert ctypes.sizeof(microphone._Format) == 18
    assert ctypes.sizeof(microphone._Capabilities) == 80
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(microphone._Header) == 48


def test_lists_the_devices_without_opening_any():
    windows = FakeWindows(["Fone de ouvido", None, "", "M" * 40])
    assert devices(windows) == [
        Device(0, "Fone de ouvido"),
        Device(2, "Microfone 3"),
        Device(3, "M" * 31),
    ]
    assert windows.calls == []
    assert devices(FakeWindows([])) == []


def test_other_systems_get_a_clear_message(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(MicrophoneError, match="só no Windows"):
        devices()
