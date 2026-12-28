"""Tela dentro do app, com vídeos gerados na hora; sem o ffmpeg, esses casos são pulados."""

import asyncio
import hashlib
import logging
import subprocess
import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from featherbox_kit import media

from .. import logic, ui
from ..timeline import Timeline

try:
    TOOLS = media.find_tools()
except media.MediaError:
    TOOLS = None
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """15 s, com um quadro-chave a cada 5 s, som e local gravado."""
    path = tmp_path_factory.mktemp("video") / "aula.mp4"
    return make(path, "-metadata", "location=-10.5-020.5/")


def make(path, *options):
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y"]
    command += ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=15"]
    command += ["-f", "lavfi", "-i", "sine=d=15", "-g", "50", "-sc_threshold", "0"]
    subprocess.run([*command, *options, str(path)], check=True)
    return path


@pytest.fixture
def context(tool_context):
    return tool_context("cortar_video")


@pytest.fixture
def page(qtbot, context, monkeypatch):
    monkeypatch.setattr(ui, "_WAIT", 20)
    page = ui.CutPage(context)
    qtbot.addWidget(page)
    page.resize(900, 900)
    yield page
    page.shutdown()


async def until(condition, limit=30.0):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "não terminou"
        QApplication.processEvents()
        await asyncio.sleep(0.01)


def ready(page):
    return page.cut_button.isEnabled() and not page.last.pixmap().isNull()


async def choose(page, path, start="", end=""):
    page.open_file(path)
    await until(lambda: page.source)
    if start:
        page.start.setText(start)
        page.end.setText(end)
    await until(lambda: ready(page))


def answer(monkeypatch, path):
    asked = []
    monkeypatch.setattr(
        ui.dialogs, "ask_save_path", lambda _, name: asked.append(name) or str(path or "")
    )
    return asked


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fake_source(**changes):
    path = changes.pop("path", "a.mp4")
    track = media.Stream(0, "video", "h264", 0, 320, 180, 0, "yuv420p", False, False, 0, 0, "")
    info = media.Info(ui.Path(path), "mov,mp4", 0.0, 20.0, 1000, (track,))
    return logic.Source(
        **({"info": info, "keyframes": (0.0, 5.0, 10.0), "copy_problem": ""} | changes)
    )


# -- escolha do trecho --
@needs_ffmpeg
def test_shows_where_the_cut_really_starts(page, video):
    async def scenario():
        await choose(page, video, "7", "12")
        text = page.real.text()
        assert "Vai começar em 00:00:05,000 (2,0 s antes do pedido)" in text
        assert "Começar em 00:00:10,000" in page.options["seguinte"].text()
        assert "continua no vídeo" in page.notes.text()
        size = page.first.pixmap().size()  # inteira, sem corte
        assert (size.width(), size.height()) == (300, 169)
        assert page.timeline.real == (page.plan.start, page.plan.end)

        page.options["seguinte"].click()
        assert not page.cut_button.isEnabled() and page.first.pixmap().isNull()
        await until(lambda: ready(page))
        assert "Vai começar em 00:00:10,000 (3,0 s depois do pedido)" in page.real.text()

        page.options["exato"].click()
        await until(lambda: ready(page))
        assert "Vai começar em 00:00:07,000 e terminar" in page.real.text()
        assert "recodifica o vídeo" in page.notes.text()

    asyncio.run(scenario())


@needs_ffmpeg
def test_location_is_told_before_the_cut(page, video, tmp_path):
    async def scenario():
        await choose(page, video)
        assert "local da gravação" in page.location.text()
        assert "Limpar metadados" in page.location.text() and not page.location.isHidden()
        await choose(page, make(tmp_path / "sem-local.mkv"))
        assert page.location.isHidden()

    asyncio.run(scenario())


@needs_ffmpeg
def test_avi_only_offers_the_exact_cut(page, video, tmp_path):
    async def scenario():
        await choose(page, make(tmp_path / "a.avi"), "2", "4")
        assert not page.options["anterior"].isEnabled()
        assert not page.options["seguinte"].isEnabled()
        assert page.options["exato"].isChecked()
        assert "não permite cortar sem recodificar" in page.only_exact.text()
        assert page.plan.exact
        await choose(page, video)  # o próximo vídeo volta ao normal
        assert page.options["anterior"].isChecked() and page.only_exact.isHidden()

    asyncio.run(scenario())


@needs_ffmpeg
def test_invalid_time_turns_the_cut_off(page, video):
    async def scenario():
        await choose(page, video, "7", "12")
        page.start.setText("sete")
        assert "Tempo inválido" in page.start_error.text() and page.end_error.isHidden()
        assert not page.cut_button.isEnabled() and page.plan is None
        page.start.setText("13")
        assert page.start_error.isHidden()
        await until(lambda: "precisa vir antes do fim" in page.real.text())
        assert not page.cut_button.isEnabled()

    asyncio.run(scenario())


def test_late_answers_are_thrown_away(page, monkeypatch):
    gates = {"velho.mp4": threading.Event(), "novo.mp4": threading.Event()}

    def slow_open(path, *, cancel):
        gates[path.name].wait(5)
        return fake_source(path=path.name)

    png = threading.Event()

    def slow_preview(source, seconds, *, cancel, max_side):
        if seconds == 5:
            png.wait(5)
        raise logic.CutError(f"imagem de {seconds}")

    monkeypatch.setattr(logic, "open_source", slow_open)
    monkeypatch.setattr(logic, "preview", slow_preview)

    async def scenario():
        page.open_file(ui.Path("velho.mp4"))
        page.open_file(ui.Path("novo.mp4"))
        gates["novo.mp4"].set()
        await until(lambda: page.source)
        gates["velho.mp4"].set()
        page.start.setText("7")
        await until(lambda: page.first.text() == "Buscando a imagem…")
        page.start.setText("12")
        png.set()
        await until(lambda: page.first.text() == "imagem de 10.0")
        assert page.source.info.path.name == "novo.mp4"
        assert page.plan.asked_start == 12
        assert not page.cut_button.isEnabled()  # sem a imagem, não corta

    asyncio.run(scenario())


def test_cancel_reading(page, monkeypatch):
    seen = []

    def endless(path, *, cancel):
        seen.append(cancel)
        cancel.wait(5)
        raise logic.Cancelled("Operação cancelada.")

    monkeypatch.setattr(logic, "open_source", endless)

    async def scenario():
        page.open_file(ui.Path("a.mp4"))
        await until(lambda: seen)
        assert "Lendo o vídeo" in page.read_status.text() and not page.stop_reading.isHidden()
        page.stop_reading.click()
        assert seen[0].is_set() and page.read_bar.isHidden()
        assert page.read_status.text() == "Leitura cancelada."

    asyncio.run(scenario())


def test_unexpected_error_does_not_reach_the_log(page, monkeypatch, caplog):
    def broken(path, *, cancel):
        raise RuntimeError("C:/segredo/filme.mp4")

    monkeypatch.setattr(logic, "open_source", broken)

    async def scenario():
        page.open_file(ui.Path("filme.mp4"))
        await until(lambda: "Erro inesperado" in page.read_status.text())

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert "RuntimeError" in caplog.text and "filme" not in caplog.text


@needs_ffmpeg
def test_search_only_fills_the_times(page, video):
    page.apply_params({"inicio": "0:07", "fim": "12", "outro": 1})
    assert page.source is None and "início em 0:07" in page.read_status.text()

    async def scenario():
        await choose(page, video)
        assert (page.plan.asked_start, page.plan.asked_end) == (7, 12)
        page.apply_params({"inicio": "2"})
        await until(lambda: ready(page) and page.plan.asked_start == 2)

    asyncio.run(scenario())
    assert page.task is None


# -- linha do tempo --
@pytest.fixture
def timeline(qtbot):
    line = Timeline()
    qtbot.addWidget(line)
    line.resize(420, 68)
    line.set_video(100.0, tuple(range(100)))
    line.set_asked((20.0, 60.0))
    moved = []
    line.start_moved.connect(lambda t: moved.append(("início", t)))
    line.end_moved.connect(lambda t: moved.append(("fim", t)))
    line.moved = moved
    return line


def test_timeline_with_the_mouse(qtbot, timeline):
    where = timeline.rect().center()
    for seconds, name in ((10, "início"), (90, "fim")):
        where.setX(round(timeline.x_of(seconds)))
        qtbot.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=where)
        assert timeline.moved.pop() == (name, seconds)
        assert not timeline.moved


def test_timeline_with_the_keyboard(qtbot, timeline):
    shift, control = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
    qtbot.keyClick(timeline, Qt.Key.Key_Right)
    qtbot.keyClick(timeline, Qt.Key.Key_Left, shift)
    qtbot.keyClick(timeline, Qt.Key.Key_Left, shift | control)
    assert timeline.moved == [("início", 21), ("fim", 59), ("fim", 59.9)]
    assert timeline.accessibleName() and "00:00:20,000" in timeline.accessibleDescription()


def test_timeline_joins_marks_that_do_not_fit(timeline):
    assert len(timeline.marks()) == 100
    timeline.set_video(100.0, tuple(n / 100 for n in range(10_000)))
    marks = timeline.marks()
    assert (
        100 < len(marks) < 140 and min(b - a for a, b in zip(marks, marks[1:], strict=False)) >= 3
    )
    timeline.grab()


# -- corte --
@needs_ffmpeg
def test_cut_saves_the_plan_on_the_screen(page, context, video, tmp_path, monkeypatch):
    folder = tmp_path / "saida"
    folder.mkdir()
    target, before = folder / "trecho.mp4", digest(video)
    asked = answer(monkeypatch, target)
    used = []
    real = logic.cut
    monkeypatch.setattr(logic, "cut", lambda s, p, *a, **k: used.append(p) or real(s, p, *a, **k))

    async def scenario():
        await choose(page, video, "7", "12")
        shown = page.plan
        page.cut_button.click()
        assert not page.cut_button.isEnabled() and not page.cancel_button.isHidden()
        await until(lambda: not page.task)
        assert used == [shown] and used[0] is shown

    asyncio.run(scenario())
    assert asked == ["aula (00-00-05 a 00-00-12).mp4"]
    text = page.status.text()
    assert str(target) in text and "Começa em 00:00:05,000 do original e dura 00:00:0" in text
    assert media.probe(TOOLS, target).duration == pytest.approx(7, abs=0.15)
    assert [p.name for p in folder.iterdir()] == ["trecho.mp4"]
    assert digest(video) == before and context.files.pending() == []


@needs_ffmpeg
def test_original_and_closed_dialog(page, video, monkeypatch):
    before = digest(video)

    async def scenario():
        await choose(page, video)
        answer(monkeypatch, None)
        page.cut_button.click()
        assert page.task is None and page.status.isHidden()
        answer(monkeypatch, video)
        page.cut_button.click()
        assert page.task is None and "nunca é alterado" in page.status.text()

    asyncio.run(scenario())
    assert digest(video) == before


@needs_ffmpeg
@pytest.mark.parametrize("closing", [False, True])
def test_stop_an_exact_cut(page, context, video, tmp_path, monkeypatch, closing):
    folder = tmp_path / "saida"
    folder.mkdir()
    answer(monkeypatch, folder / "trecho.mp4")
    real, running = media.run, []

    def slow(tools, arguments, **options):
        # Em tempo real, para dar tempo de cancelar com o ffmpeg trabalhando.
        running.append(True)
        try:
            return real(tools, ["-re", *arguments], **options)
        finally:
            running.pop()

    async def scenario():
        await choose(page, video, "1", "14")
        page.options["exato"].click()
        await until(lambda: ready(page))
        monkeypatch.setattr(logic.media, "run", slow)
        page.cut_button.click()
        await until(lambda: list(folder.iterdir()))  # o parcial já existe
        started = time.monotonic()
        if closing:
            page.shutdown()
        else:
            page.cancel_button.click()
        await until(lambda: not running and not list(folder.iterdir()))
        assert time.monotonic() - started < 5
        await until(lambda: not page.task)

    asyncio.run(scenario())
    assert not list(folder.iterdir()) and context.files.pending() == []
    assert "cancelado" in page.status.text()


@needs_ffmpeg
def test_screen_never_waits_for_ffmpeg(page, video, tmp_path, monkeypatch):
    """Todo uso do ffmpeg fica fora da thread da tela; medir pausas falharia em máquina ocupada."""
    answer(monkeypatch, tmp_path / "trecho.mp4")
    threads, real = [], media.run_program

    def watched(*args, **options):
        threads.append(threading.current_thread())
        return real(*args, **options)

    monkeypatch.setattr(media, "run_program", watched)

    async def scenario():
        await choose(page, video, "7", "12")
        page.cut_button.click()
        await until(lambda: not page.task)

    asyncio.run(scenario())
    assert (tmp_path / "trecho.mp4").exists()
    assert len(threads) > 5 and threading.main_thread() not in threads


# -- placa de vídeo --
def card(monkeypatch, hardware):
    from featherbox_kit import h264
    from featherbox_kit.qt import hardware_option

    monkeypatch.setattr(hardware_option, "find_program", lambda name: "C:/ffmpeg.exe")
    monkeypatch.setattr(h264, "detect", lambda ffmpeg: hardware)
    return h264


@needs_ffmpeg
def test_video_card_is_off_and_only_for_the_exact_cut(page, video, tmp_path, monkeypatch):
    from featherbox_kit.h264 import Hardware

    card(monkeypatch, Hardware("h264_nvenc", "NVIDIA"))
    folder = tmp_path / "saida"
    folder.mkdir()
    answer(monkeypatch, folder / "trecho.mp4")
    asked = []

    def fake(source, plan, partial, *, gpu, **options):
        asked.append(gpu)
        partial.write_bytes(b"x")
        return logic.Result(partial, plan.start, plan.end - plan.start, (*plan.notes, "nota"))

    monkeypatch.setattr(logic, "cut", fake)

    async def cut():
        page.cut_button.click()
        await until(lambda: not page.task)

    async def scenario():
        assert not page.gpu.box.isChecked() and not page.gpu.box.isEnabled()
        await choose(page, video, "7", "12")
        await until(lambda: page.gpu.hardware)  # o teste da placa acabou
        assert not page.gpu.box.isEnabled() and not page.gpu.box.isChecked()  # sem recodificar
        page.gpu.box.setChecked(True)  # marcada, ainda não vale: o corte copia
        await cut()
        page.options["exato"].click()
        await until(lambda: ready(page))
        assert page.gpu.box.isEnabled() and "arquivo costuma sair maior" in page.gpu.note.text()
        page.gpu.box.setChecked(False)
        await cut()
        page.gpu.box.setChecked(True)
        await cut()
        assert "nota" in page.status.text()  # o aviso da placa aparece junto do resultado

    asyncio.run(scenario())
    assert asked == [False, False, True]


@needs_ffmpeg
def test_video_card_that_is_not_there_is_explained(page, video, monkeypatch):
    from featherbox_kit.h264 import Hardware

    h264 = card(monkeypatch, Hardware())

    async def scenario():
        await choose(page, video, "7", "12")
        page.options["exato"].click()
        await until(lambda: page.gpu.note.text() == h264.NO_HARDWARE)
        assert not page.gpu.box.isEnabled() and not page.gpu.chosen()

    asyncio.run(scenario())
