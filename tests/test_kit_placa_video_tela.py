"""Opção da placa de vídeo nas telas: nasce desligada e só fica disponível depois do teste."""

from __future__ import annotations

import asyncio
import threading

import pytest

from featherbox_kit import h264
from featherbox_kit.qt import hardware_option
from featherbox_kit.qt.hardware_option import HardwareOption
from featherbox_kit.qt.host import StandaloneContext


@pytest.fixture
def context(tmp_path):
    result = StandaloneContext("exemplo", models_dir=tmp_path / "modelos")
    yield result
    result.close()


def checked(option: HardwareOption) -> None:
    """Pede o teste e espera a resposta chegar à tela."""

    async def main():
        option.check()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if option.note.text() != h264.CHECKING:
                return

    asyncio.run(main())


def found(monkeypatch, hardware: h264.Hardware | None):
    threads = []

    def detect(ffmpeg):
        threads.append(threading.current_thread())
        return hardware

    monkeypatch.setattr(
        hardware_option, "find_program", lambda name: None if hardware is None else "C:/ffmpeg.exe"
    )
    monkeypatch.setattr(h264, "detect", detect)
    return threads


def test_starts_off_disabled_and_untested(qtbot, context):
    option = HardwareOption(context)
    qtbot.addWidget(option)
    assert option.box.text() == "Codificar na placa de vídeo"
    assert not option.box.isChecked() and not option.box.isEnabled() and not option.chosen()
    assert option.note.text() == h264.CHECKING
    option.check()  # sem a janela em execução, não faz nada
    assert option.note.text() == h264.CHECKING


def test_available_after_the_test_and_still_off(qtbot, context, monkeypatch):
    threads = found(monkeypatch, h264.Hardware("h264_nvenc", "NVIDIA"))
    option = HardwareOption(context)
    qtbot.addWidget(option)
    checked(option)
    assert threads and threads[0] is not threading.main_thread()  # fora da thread da janela
    assert option.box.isEnabled() and not option.box.isChecked() and not option.chosen()
    assert "NVIDIA" in option.note.text() and "maior" in option.note.text()
    option.box.setChecked(True)
    assert option.chosen()
    option.allow(False)  # trabalho em andamento: a escolha fica, mas não pode ser mudada
    assert not option.box.isEnabled() and option.chosen()
    option.allow(True)
    assert option.box.isEnabled()
    checked(option)
    assert len(threads) == 1  # o teste não se repete


def test_unavailable_stays_disabled_and_explains(qtbot, context, monkeypatch):
    found(monkeypatch, h264.Hardware())
    option = HardwareOption(context)
    qtbot.addWidget(option)
    checked(option)
    assert not option.box.isEnabled() and option.note.text() == h264.NO_HARDWARE
    option.box.setChecked(True)  # nem marcada por engano ela vale
    assert not option.chosen()


def test_without_ffmpeg_says_so_and_asks_again_later(qtbot, context, monkeypatch):
    threads = found(monkeypatch, None)
    option = HardwareOption(context)
    qtbot.addWidget(option)
    checked(option)
    assert not option.box.isEnabled() and option.note.text() == h264.NO_FFMPEG and not threads
    found(monkeypatch, h264.Hardware("h264_amf", "AMD"))
    option.note.setText(h264.CHECKING)
    checked(option)
    assert option.box.isEnabled() and "AMD" in option.note.text()


def test_a_test_that_breaks_leaves_the_option_off(qtbot, context, monkeypatch):
    monkeypatch.setattr(hardware_option, "find_program", lambda name: "C:/ffmpeg.exe")
    monkeypatch.setattr(h264, "detect", lambda ffmpeg: 1 / 0)
    option = HardwareOption(context)
    qtbot.addWidget(option)
    checked(option)
    assert not option.box.isEnabled() and not option.chosen()
    assert option.note.text() == h264.NO_HARDWARE
