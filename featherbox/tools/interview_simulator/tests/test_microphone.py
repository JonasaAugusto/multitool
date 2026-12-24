"""Tudo com um Windows de mentira: nenhum teste lista nem abre um microfone de verdade."""

import ctypes
import gc
import sys
import threading
import time

import pytest

from .. import microphone
from ..microphone import BLOCKS, Device, Microphone, MicrophoneError, devices


class FakeWindows:
    """As funções do Windows que o módulo usa. ``fail`` diz qual falha e com que código."""

    def __init__(self, names=("Microfone de teste",), *, fail=None):
        self.names = list(names)
        self.fail = fail or {}
        self.calls = []
        self.sound = []  # blocos que o microfone ainda vai entregar
        self.queued = []
        self.opened = None
        self.is_open = False
        self.event = threading.Event()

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

    def CreateEventW(self, *_):
        return 77

    def SetEvent(self, event):
        self.event.set()
        return 1

    def CloseHandle(self, event):
        self.calls.append("CloseHandle")
        return 1

    def WaitForSingleObject(self, event, milliseconds):
        """Entrega o próximo bloco; sem som, o tempo passa na hora."""
        if self.event.is_set():
            self.event.clear()
            return 0
        if not self.sound or not self.queued:
            return 258
        header, sound = self.queued.pop(0), self.sound.pop(0)
        ctypes.memmove(header.data, sound, len(sound))
        header.recorded = len(sound)
        header.flags |= 1
        return 0

    def waveInOpen(self, handle, number, sound, event, instance, flags):
        code = self._answer("open")
        if code == 0:
            handle._obj.value = 1234
            self.is_open = True
            self.opened = (number, sound._obj.samples_per_second, sound._obj.channels, flags)
        return code

    def waveInPrepareHeader(self, handle, header, size):
        return self._answer("prepare")

    def waveInAddBuffer(self, handle, header, size):
        code = self._answer("add")
        if code == 0:
            self.queued.append(header._obj)
        return code

    def waveInStart(self, handle):
        return self._answer("start")

    def waveInStop(self, handle):
        return self._answer("stop")

    def waveInReset(self, handle):
        return self._answer("reset")

    def waveInUnprepareHeader(self, handle, header, size):
        assert self.is_open
        return self._answer("unprepare")

    def waveInClose(self, handle):
        code = self._answer("close")
        self.is_open = self.is_open and code != 0
        return code


CLOSING = ["stop", "reset", *["unprepare"] * BLOCKS, "close", "CloseHandle"]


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


def test_delivers_the_blocks_in_order_and_closes_in_order():
    windows = FakeWindows()
    blocks = [bytes([number]) * 2048 for number in range(20)]  # mais que os oito: há reuso
    windows.sound = [*blocks, b"fim!"]
    with Microphone(api=windows) as mic:
        assert windows.opened == (0xFFFFFFFF, 16000, 1, 0x50000)
        assert [mic.read() for _ in range(20)] == blocks
        assert mic.read() == b"fim!"  # bloco incompleto vem só com o que foi gravado
        before = len(windows.calls)
    assert windows.calls[before:] == CLOSING
    assert not windows.is_open


def test_closes_once_even_with_an_error_inside_the_with():
    windows = FakeWindows()
    with pytest.raises(ZeroDivisionError), Microphone(api=windows) as mic:
        _ = 1 / 0
    mic.close()
    mic.close()
    assert windows.calls.count("close") == 1
    with pytest.raises(MicrophoneError, match="fechado"):
        mic.read()


def test_forgotten_microphone_is_closed():
    windows = FakeWindows()
    Microphone(api=windows)
    gc.collect()
    assert not windows.is_open


def test_close_from_another_thread_wakes_the_reader():
    windows = FakeWindows()

    def wait(event, milliseconds):
        waiting.set()
        if not windows.event.wait(milliseconds / 1000):
            return 258
        windows.event.clear()
        return 0

    waiting = threading.Event()
    windows.WaitForSingleObject = wait
    mic = Microphone(api=windows)
    errors = []

    def reader():
        try:
            mic.read(timeout=30)
        except MicrophoneError as error:
            errors.append(str(error))

    thread = threading.Thread(target=reader, daemon=True)
    started = time.monotonic()
    thread.start()
    assert waiting.wait(5)
    mic.close()
    thread.join(5)
    assert not thread.is_alive() and time.monotonic() - started < 10
    assert errors == ["O microfone foi fechado."]
    assert windows.calls.count("close") == 1


def test_two_threads_closing_close_once():
    windows = FakeWindows()
    mic = Microphone(api=windows)
    threads = [threading.Thread(target=mic.close) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert windows.calls.count("close") == windows.calls.count("CloseHandle") == 1


def test_unplugged_device_is_noticed_and_closed():
    windows = FakeWindows()
    windows.sound = [b"ab"]
    mic = Microphone(api=windows)
    assert mic.read(0.01) == b"ab"
    assert mic.read(1.0) == b""  # um segundo ainda pode ser só atraso
    with pytest.raises(MicrophoneError, match="parou de enviar som"):
        mic.read(1.0)
    assert not windows.is_open


def test_sound_restarts_the_count_of_quiet_seconds():
    windows = FakeWindows()
    mic = Microphone(api=windows)
    for _ in range(3):
        assert mic.read(1.5) == b""
        windows.sound = [b"ab"]
        assert mic.read(1.5) == b"ab"
    mic.close()


@pytest.mark.parametrize("step", ["prepare", "add", "start"])
def test_failure_while_opening_leaves_nothing_open(step):
    windows = FakeWindows(fail={step: 7})
    with pytest.raises(MicrophoneError, match="Faltou memória"):
        Microphone(api=windows)
    assert not windows.is_open and windows.calls[-1] == "CloseHandle"


def test_failure_while_reading_closes():
    windows = FakeWindows()
    windows.sound = [b"ab"]
    mic = Microphone(api=windows)
    windows.fail["add"] = 6
    with pytest.raises(MicrophoneError, match="não está mais conectado"):
        mic.read()
    assert not windows.is_open


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (1, "ajustes de privacidade"),
        (3, "ajustes de privacidade"),
        (4, "em uso por outro programa"),
        (2, "não está mais conectado"),
        (32, "formato"),
        (999, "código 999"),
    ],
)
def test_each_refusal_has_its_own_message(code, message):
    windows = FakeWindows(fail={"open": code})
    with pytest.raises(MicrophoneError, match=message):
        Microphone(api=windows)
    assert "close" not in windows.calls and windows.calls[-1] == "CloseHandle"


def test_without_a_microphone_nothing_is_opened():
    windows = FakeWindows([])
    with pytest.raises(MicrophoneError, match="Nenhum microfone encontrado"):
        Microphone(api=windows)
    assert windows.calls == []


def test_the_chosen_device_is_followed_when_the_numbers_change():
    chosen = Device(0, "Fone")
    windows = FakeWindows(["Webcam", "Fone"])
    Microphone(chosen, api=windows).close()
    assert windows.opened[0] == 1
    for names in (["Webcam"], ["Webcam", "Fone", "Fone"]):  # sumiu, ou não dá para saber qual
        windows = FakeWindows(names)
        with pytest.raises(MicrophoneError, match="não está mais conectado"):
            Microphone(chosen, api=windows)
        assert windows.opened is None


def test_device_gone_at_closing_counts_as_closed():
    windows = FakeWindows(fail={"close": 6})
    Microphone(1, api=windows).close()
    assert windows.calls.count("close") == 1


def test_unconfirmed_closing_is_said_and_can_be_repeated():
    windows = FakeWindows(fail={"close": 33})
    mic = Microphone(api=windows)
    with pytest.raises(MicrophoneError, match="não confirmou"):
        mic.close()
    windows.fail.clear()
    mic.close()
    assert not windows.is_open
