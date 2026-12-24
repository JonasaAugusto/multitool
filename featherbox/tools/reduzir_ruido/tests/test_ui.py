"""Tela com som gerado na hora, processo falso no lugar do modelo e servidor local no da internet.

Nada toca nos alto-falantes: a função que toca é trocada em todos os testes.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import multiprocessing
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QApplication

from featherbox_kit import media
from featherbox_kit.download import ModelFile
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import logic, model, player, ui
from .test_media import TOOLS, digest, ffmpeg, sound

needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")
DATA = bytes(range(256)) * 4000
TONE = "aevalsrc='sin(440*2*PI*t)/2':s=48000:d={}"


def half_process(queue, task):
    """No lugar do modelo: devolve o som com metade do volume."""
    data = np.fromfile(task["source"], "<f4") / 2
    data.astype("<f4").tofile(task["destination"])
    queue.put(("progress", 1.0))
    queue.put(("done", None))


def stuck_process(queue, task):
    """Começa a gravar e nunca termina: só o cancelamento o encerra."""
    Path(task["destination"]).write_bytes(b"pela metade")
    queue.put(("progress", 0.25))
    time.sleep(600)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture(autouse=True)
def heard(monkeypatch):
    """O que seria tocado: (quadros, pico) de cada som, e None a cada parada."""
    sounds = []

    def play(path):
        with wave.open(str(path)) as file:
            data = np.frombuffer(file.readframes(file.getnframes()), "<i2")
            sounds.append((file.getnframes(), int(np.abs(data.astype(int)).max())))

    monkeypatch.setattr(player, "available", lambda: True)
    monkeypatch.setattr(player, "play", play)
    monkeypatch.setattr(player, "stop", lambda: sounds.append(None))
    return sounds


@pytest.fixture
def context(tmp_path, loop):
    context = StandaloneContext("reduzir_ruido", models_dir=tmp_path / "modelos")
    yield context
    loop.run_until_complete(context.cancel_tasks())
    context.close()


@pytest.fixture
def page(qtbot, context):
    page = ui.NoisePage(context)
    qtbot.addWidget(page)
    yield page
    page.shutdown()


@pytest.fixture
def ready(context, page, monkeypatch):
    """O modelo no lugar, vazio, e o processo falso."""
    file = context.models_dir / model.FOLDER / model.FILE.name
    file.parent.mkdir(parents=True)
    with file.open("wb") as stream:
        stream.truncate(model.FILE.size)
    page.on_show()
    use(monkeypatch, half_process)


def use(monkeypatch, target):
    original = getattr(logic.clean, "func", logic.clean)
    monkeypatch.setattr(logic, "clean", functools.partial(original, target=target))


async def until(condition, limit=30.0):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "não terminou"
        QApplication.processEvents()
        await asyncio.sleep(0.01)


def wait(loop, condition, limit=30.0):
    loop.run_until_complete(until(condition, limit))


def choose(loop, page, path):
    page.open_file(path)
    wait(loop, lambda: page._reading is None)


def finish(loop, page):
    wait(loop, lambda: page.job is None)


def listen(loop, page, button, sounds):
    before = sum(item is not None for item in sounds)
    button.click()
    wait(loop, lambda: sum(item is not None for item in sounds) > before)
    return sounds[-1]


def tone(folder, name="voz.wav", seconds=3):
    return sound(folder / name, source=TONE.format(seconds))


def leftovers(context):
    return list(context.files.folder.iterdir())


# -- abertura e modelo ---------------------------------------------------------
def test_opening_downloads_nothing_and_warns(page, monkeypatch):
    monkeypatch.setattr(model, "download", lambda *_: pytest.fail("não deveria baixar"))
    card = page.model_card
    assert "10 MB" in card.download_button.text() and "ainda não baixado" in card.status.text()
    assert "Apache-2.0" in card.details.text()
    assert "huggingface.co/Ceva-IP/DPDFNet" in card.details.text()
    texts = [label.text() for label in page.findChildren(ui.QLabel)]
    assert logic.MUSIC_WARNING in texts and logic.FAST_NOTE in texts
    assert page.warning.text() == logic.QUALITY_WARNING and not page.warning.isHidden()
    assert page.strength.value() == 75 and "75%" in page.strength_label.text()
    for control in (page.run_button, page.prepare_button, page.save_button, page.treated_button):
        assert not control.isEnabled()


def test_strength_can_come_from_the_search(page):
    page.apply_params({"intensidade": 40, "outra": 1})
    assert page.strength.value() == 40
    for value in ("90", 101, -1, True, None):
        page.apply_params({"intensidade": value})
    assert page.strength.value() == 40


@pytest.fixture
def server(monkeypatch):
    """Entrega metade e espera ``state.go`` para o resto."""
    state = SimpleNamespace(ranges=[], go=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = self.headers.get("Range")
            state.ranges.append(wanted)
            start = int(wanted[6:-1]) if wanted else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(DATA) - start))
            self.end_headers()
            try:
                self.wfile.write(DATA[start : len(DATA) // 2])
                self.wfile.flush()
                while not state.go.wait(0.02):  # aos poucos, para o cancelamento ser percebido
                    self.wfile.flush()
                self.wfile.write(DATA[max(start, len(DATA) // 2) :])
            except OSError:
                pass

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setattr(model, "huggingface_url", lambda _r, _v, name: f"{address}/{name}")
    file = ModelFile(model.FILE.name, len(DATA), hashlib.sha256(DATA).hexdigest())
    monkeypatch.setattr(model, "FILE", file)
    yield state
    state.go.set()
    httpd.shutdown()
    httpd.server_close()


def test_download_stops_and_continues(loop, server, page, context, monkeypatch):
    card = page.model_card
    folder = context.models_dir / model.FOLDER
    card.download_button.click()
    wait(loop, lambda: card._progress.done > 0 and any(folder.rglob("*.part")))
    card.stop_button.click()
    server.go.set()
    wait(loop, lambda: not card.download_button.isHidden())
    assert "mantida" in card.message.text() and "incompleto" in card.status.text()
    kept = next(folder.rglob("*.part")).stat().st_size
    assert 0 < kept < len(DATA) and not card.ready
    card.download_button.click()
    wait(loop, lambda: card.ready)
    assert server.ranges == [None, f"bytes={kept}-"]
    assert model.locate(context.models_dir).read_bytes() == DATA
    monkeypatch.setattr(dialogs, "confirm", lambda *_: True)
    card.remove_button.click()
    assert not card.ready and model.locate(context.models_dir) is None


# -- arquivo -------------------------------------------------------------------
@needs_ffmpeg
def test_without_the_model_only_the_fast_method_works(loop, page, tmp_path, monkeypatch):
    monkeypatch.setattr(model, "download", lambda *_: pytest.fail("não deveria baixar"))
    choose(loop, page, tone(tmp_path))
    assert "Áudio de 00:00:03" in page.file_label.text() and page.track.isHidden()
    assert "Falta o modelo" in page.run_hint.text() and not page.run_button.isEnabled()
    page.methods["rapido"].setChecked(True)
    assert page.run_hint.isHidden() and page.run_button.isEnabled()
    page.run_button.click()
    finish(loop, page)
    assert page.save_button.isEnabled() and "Ainda não salvo" in page.whole_follow.status.text()


@needs_ffmpeg
def test_chooses_the_track_of_a_video(loop, page, ready, tmp_path, monkeypatch):
    video = tmp_path / "aula.mkv"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=2", "-f", "lavfi", "-i", TONE.format(2)),
        *("-f", "lavfi", "-i", "anullsrc=cl=stereo:r=48000:d=2", "-map", "0", "-map", "1"),
        *("-map", "2", "-c:v", "ffv1", "-c:a", "pcm_s16le", video),
    )
    choose(loop, page, video)
    assert not page.track.isHidden() and page.track.count() == 2 and page.format.isHidden()
    assert "Faixa 2" in page.track.itemText(1) and "2 canais" in page.track.itemText(1)
    page.track.setCurrentIndex(1)
    page.treat()
    finish(loop, page)
    assert page.whole.audio.channels == 2
    target = tmp_path / "saida.mkv"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *_a, **_k: str(target))
    page.save()
    finish(loop, page)
    assert "a outra ficou de fora" in page.whole_follow.status.text()
    assert media.probe(TOOLS, target).video is not None
    page.track.setCurrentIndex(0)  # o que foi tratado é da outra faixa
    assert not page.save_button.isEnabled() and page.run_button.isEnabled()


@needs_ffmpeg
def test_file_without_sound(loop, page, tmp_path):
    file = tmp_path / "a.txt.wav"
    file.write_text("nada")
    choose(loop, page, file)
    assert page.info is None and page.file_status.property("level") == "error"
    assert not page.run_button.isEnabled()


# -- trecho e som --------------------------------------------------------------
@needs_ffmpeg
def test_excerpt_alternates_at_the_same_point(loop, page, context, ready, heard, tmp_path):
    choose(loop, page, tone(tmp_path, seconds=20))
    page.start.setTime(QTime(0, 0, 2))
    page.prepare_button.click()
    assert context.signal[0] == "busy"
    finish(loop, page)
    assert page.excerpt.audio.excerpt and page.excerpt.audio.samples == 15 * 48_000
    assert page.whole is None and not page.save_button.isEnabled()

    frames, peak = listen(loop, page, page.original_button, heard)
    assert frames == 15 * 48_000 and abs(peak - 16_383) < 50
    assert "original" in page.sound_status.text() and page.stop_button.isEnabled()
    page._since -= 5  # como se tivessem passado 5 s
    frames, peak = listen(loop, page, page.treated_button, heard)
    assert heard[-2] is None  # o anterior parou antes
    assert 9 * 48_000 < frames <= 10 * 48_000
    assert abs(peak - 16_383 * (1 - 0.5 * 0.75)) < 50 and "75%" in page.sound_status.text()

    page.strength.setValue(100)  # para o som, e o próximo continua de onde ele estava
    assert heard[-1] is None and page.sound_status.isHidden()
    frames, peak = listen(loop, page, page.treated_button, heard)
    assert frames <= 10 * 48_000 and abs(peak - 8_191) < 50
    page.stop_button.click()
    assert heard[-1] is None
    assert listen(loop, page, page.original_button, heard)[0] == 15 * 48_000
    page._end_of_sound.timeout.emit()
    assert not page.stop_button.isEnabled()
    assert not list(page.excerpt.folder.glob("*.wav"))

    page.start.setTime(QTime(0, 0, 3))  # outro trecho: precisa preparar de novo
    assert not page.treated_button.isEnabled() and page.prepare_button.isEnabled()
    assert page.sample_follow.status.isHidden()  # "Trecho pronto" era do anterior


@needs_ffmpeg
def test_sound_that_cannot_play(loop, page, ready, tmp_path, monkeypatch):
    def refuse(_path):
        raise RuntimeError("Failed to play sound")

    choose(loop, page, tone(tmp_path))
    page.prepare()
    finish(loop, page)
    monkeypatch.setattr(player, "play", refuse)
    page.treated_button.click()
    wait(loop, lambda: page._listening is None)
    assert "não conseguiu tocar" in page.sound_status.text()
    assert page.treated_button.isEnabled()


def test_without_winsound_the_buttons_disappear(page, monkeypatch):
    monkeypatch.setattr(player, "available", lambda: False)
    page.on_show()
    assert page.original_button.isHidden() and page.treated_button.isHidden()
    assert "só funciona no Windows" in page.listen_hint.text()


@needs_ffmpeg
def test_hiding_the_page_stops_the_sound(loop, page, ready, heard, tmp_path):
    page.show()
    choose(loop, page, tone(tmp_path))
    page.prepare()
    finish(loop, page)
    listen(loop, page, page.treated_button, heard)
    page.hide()
    assert heard[-1] is None and page._sound is None


# -- arquivo inteiro e gravação ------------------------------------------------
@needs_ffmpeg
def test_new_strength_does_not_treat_again(
    loop, page, context, ready, heard, tmp_path, monkeypatch
):
    source = tone(tmp_path, seconds=20)
    before = digest(source)
    choose(loop, page, source)
    page.run_button.click()
    finish(loop, page)
    monkeypatch.setattr(logic, "clean", lambda *_a, **_k: pytest.fail("tratou de novo"))
    page.start.setTime(QTime(0, 0, 18))  # qualquer ponto, sem preparar
    assert listen(loop, page, page.treated_button, heard)[0] == 2 * 48_000

    names, peaks = [], []
    for strength in (100, 0):
        page.strength.setValue(strength)
        target = tmp_path / f"saida-{strength}.wav"
        target.write_bytes(b"antigo")

        def ask(_parent, name, _target=target, **_options):
            names.append(name)
            return str(_target)

        monkeypatch.setattr(dialogs, "ask_save_path", ask)
        page.save_button.click()
        finish(loop, page)
        text = page.whole_follow.status.text()
        assert "Salvo em" in text and "00:00:20" in text and f"{strength}%" in text
        raw = logic.extract(target, tmp_path)
        peaks.append(float(np.abs(np.fromfile(raw.path, "<f4")).max()))
    assert names == ["voz-sem-ruido.wav"] * 2
    assert peaks == pytest.approx([0.25, 0.5], abs=0.01)
    assert digest(source) == before and not list(tmp_path.glob(".parcial-*"))


@needs_ffmpeg
def test_refused_destinations(loop, page, ready, tmp_path, monkeypatch):
    source = tone(tmp_path)
    before = digest(source)
    choose(loop, page, source)
    page.treat()
    finish(loop, page)
    monkeypatch.setattr(logic, "export", lambda *_a, **_k: pytest.fail("gravou"))
    for chosen, shown in (
        ("", "Ainda não salvo"),
        (source, "nunca é alterado"),
        (tmp_path / "saida.txt", "precisa terminar em .wav"),
    ):
        monkeypatch.setattr(dialogs, "ask_save_path", lambda *_a, _c=chosen, **_k: str(_c))
        page.save()
        assert page.job is None and shown in page.whole_follow.status.text()
    assert digest(source) == before


@needs_ffmpeg
def test_errors_keep_paths_out(loop, page, context, ready, tmp_path, monkeypatch, caplog):
    choose(loop, page, tone(tmp_path))
    for error, shown in (
        (logic.NoiseError("Faltou memória."), "Faltou memória."),
        (PermissionError(13, "negado", "C:/segredo"), "Confira o espaço"),
        (ValueError("C:/segredo"), "Erro inesperado"),
    ):

        def broken(*_args, _error=error, **_options):
            raise _error

        monkeypatch.setattr(logic, "clean", broken)
        with caplog.at_level(logging.DEBUG):
            page.treat()
            finish(loop, page)
        assert shown in page.whole_follow.status.text() and page.run_button.isEnabled()
        assert leftovers(context) == []
    assert "segredo" not in caplog.text and "PermissionError" in caplog.text


# -- cancelamento e encerramento -----------------------------------------------
@needs_ffmpeg
def test_cancel_ends_the_process(loop, page, context, ready, tmp_path, monkeypatch):
    use(monkeypatch, stuck_process)
    choose(loop, page, tone(tmp_path))
    page.treat()
    follow = page.whole_follow
    wait(loop, lambda: "25%" in follow.status.text())
    assert "Falta" not in follow.status.text()  # sem estimativa antes de medir
    assert follow.bar.value() == 250 and not page.model_card.remove_button.isEnabled()
    page.job.stage_started -= 60
    page._tick()
    assert "Falta cerca de 4 min" in follow.status.text()
    follow.cancel_button.click()
    finish(loop, page)
    assert "Nada foi gravado" in follow.status.text() and page.run_button.isEnabled()
    assert multiprocessing.active_children() == [] and leftovers(context) == []


@needs_ffmpeg
def test_other_file_drops_the_work(loop, page, context, ready, heard, tmp_path, monkeypatch):
    first, second = tone(tmp_path), tone(tmp_path, "b.wav", 2)
    choose(loop, page, first)
    page.treat()
    finish(loop, page)
    listen(loop, page, page.treated_button, heard)
    choose(loop, page, second)
    assert heard[-1] is None and leftovers(context) == [] and not page.save_button.isEnabled()

    use(monkeypatch, stuck_process)
    page.treat()
    task = page.task
    wait(loop, lambda: "25%" in page.whole_follow.status.text())
    choose(loop, page, first)
    wait(loop, task.done, 5)
    wait(loop, lambda: leftovers(context) == [], 5)
    assert page.job is None and page.whole is None and page.whole_follow.status.isHidden()
    assert multiprocessing.active_children() == []


@needs_ffmpeg
@pytest.mark.parametrize("how", ["fechar a tela", "cancelar as tarefas"])
@pytest.mark.parametrize("step", ["extrair", "tratar", "ouvir", "salvar"])
def test_closing_leaves_nothing(
    loop, page, context, ready, heard, tmp_path, monkeypatch, step, how
):
    source = tone(tmp_path)
    choose(loop, page, source)
    entered = threading.Event()

    def slow(*_args, cancel, **_options):
        entered.set()
        assert cancel.wait(20)
        raise logic.Cancelled("Operação cancelada.")

    if step == "extrair":
        monkeypatch.setattr(logic, "extract", slow)
        page.prepare()
        wait(loop, entered.is_set)
    elif step == "tratar":
        use(monkeypatch, stuck_process)
        page.treat()
        wait(loop, lambda: "25%" in page.whole_follow.status.text())
    else:
        page.treat()
        finish(loop, page)
        if step == "ouvir":
            listen(loop, page, page.treated_button, heard)
        else:
            monkeypatch.setattr(logic, "export", slow)
            monkeypatch.setattr(
                dialogs, "ask_save_path", lambda *_a, **_k: str(tmp_path / "saida.wav")
            )
            page.save()
            wait(loop, entered.is_set)
    if how == "cancelar as tarefas":
        loop.run_until_complete(context.cancel_tasks())
        page.shutdown()
    else:
        page.shutdown()
        loop.run_until_complete(context.cancel_tasks())
    assert multiprocessing.active_children() == [] and leftovers(context) == []
    assert step != "ouvir" or heard[-1] is None
    assert not (tmp_path / "saida.wav").exists() and not list(tmp_path.glob(".parcial-*"))


@needs_ffmpeg
def test_inside_the_app(qtbot, tool_context, loop, tmp_path, monkeypatch):
    """Dentro do app, nada fica na Lixeira."""
    context = tool_context("reduzir_ruido")
    page = context.app.registry.page_class("reduzir_ruido")(context)
    qtbot.addWidget(page)
    choose(loop, page, tone(tmp_path))
    page.methods["rapido"].setChecked(True)
    page.treat()
    assert context.app.hub.signals
    finish(loop, page)
    target = tmp_path / "saida.wav"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *_a, **_k: str(target))
    folder = page.whole.folder
    page.save()
    finish(loop, page)
    assert target.is_file() and context.app.trash.count_pending() == 0
    assert not context.app.hub.signals
    page.shutdown()
    assert not folder.exists()


def test_time_is_rounded_up():
    assert ui.spent(3.2) == "4 s" and ui.spent(91) == "2 min"
