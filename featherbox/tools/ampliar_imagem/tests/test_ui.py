"""Tela sem modelo e sem internet: o processo separado é de verdade, e a rede é falsa."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import hashlib
import logging
import multiprocessing
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from featherbox_kit.download import ModelFile
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import images, logic, model, model_card, ui
from .test_cli import fake_process

DATA = bytes(range(256)) * 4000


def stuck_process(queue, task):
    """Começa a gravar e nunca termina: só o cancelamento o encerra."""
    task["destination"].write_bytes(b"pela metade")
    queue.put(("stage", "Ampliando…"))
    queue.put(("progress", (0.25, 200.0)))
    time.sleep(600)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def context(tmp_path, monkeypatch, loop):
    monkeypatch.setattr(logic, "available_memory", lambda: 8_000_000_000)
    context = StandaloneContext("ampliar_imagem", models_dir=tmp_path / "modelos")
    yield context
    loop.run_until_complete(context.cancel_tasks())
    context.close()


@pytest.fixture
def page(qtbot, context):
    page = ui.UpscalePage(context)
    qtbot.addWidget(page)
    yield page
    page.shutdown()


@pytest.fixture
def ready(context, page, monkeypatch):
    """Os dois modelos no lugar, vazios, e o processo falso."""
    for chosen in model.MODELS.values():
        folder = context.models_dir / chosen.folder
        folder.mkdir()
        with (folder / chosen.file.name).open("wb") as stream:
            stream.truncate(chosen.file.size)
    page.on_show()
    use(monkeypatch, fake_process)


def use(monkeypatch, target):
    original = getattr(logic.enlarge, "func", logic.enlarge)
    monkeypatch.setattr(logic, "enlarge", functools.partial(original, target=target))


def photo(folder, name="foto.png", size=(40, 30), mode="RGB", **options):
    path = folder / name
    Image.new(mode, size, "red" if mode == "RGB" else 0).save(path, **options)
    return path


async def until(condition, limit=30.0):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "não terminou"
        QApplication.processEvents()
        await asyncio.sleep(0.01)


def choose(loop, page, path):
    page.open_image(path)
    loop.run_until_complete(until(lambda: page._reading is None))


def leftovers(context):
    return [path for path in context.files.folder.rglob("*") if path.is_file()]


# -- escolha -----------------------------------------------------------------
def test_opening_downloads_nothing(page, monkeypatch):
    monkeypatch.setattr(model, "download", lambda *_: pytest.fail("não deveria baixar"))
    for quality, size in (("rapido", "5 MB"), ("maximo", "64 MB")):
        assert size in page.models.rows[quality].download.text()
        assert "ainda não baixado" in page.models.rows[quality].status.text()
    assert not page.warning.isHidden() and page.warning.text() == logic.WARNING
    assert page._quality() == "rapido" and page._factor() == 2
    assert not page.run_button.isEnabled()
    page.apply_params({"fator": "4", "x": 1})
    assert page._factor() == 4
    page.apply_params({"fator": "9"})
    assert page._factor() == 4


def test_sizes_of_the_chosen_image(loop, page, tmp_path):
    choose(loop, page, photo(tmp_path))
    assert "40 x 30" in page.file_label.text()
    assert "80 x 60" in page.factors[2].text() and "160 x 120" in page.factors[4].text()
    assert "baixe o modelo rápido" in page.hint.text()
    page.factors[4].setChecked(True)
    choose(loop, page, photo(tmp_path, "grande.png", (2600, 2600), "1"))
    assert not page.factors[4].isEnabled() and page.factors[2].isEnabled()
    assert page._factor() == 2 and "limite de 100 megapixels" in page.size_reason.text()
    choose(loop, page, photo(tmp_path, "enorme.png", (5100, 5000), "1"))
    assert "25 megapixels" in page.image_status.text() and page.info is None


def test_format_and_transparency(loop, page, ready, tmp_path):
    choose(loop, page, photo(tmp_path, "a.jpg"))
    assert page.format.currentData() == "jpg" and page.run_button.isEnabled()
    choose(loop, page, photo(tmp_path, "b.png", mode="RGBA"))
    assert page.format.currentData() == "png" and page.run_button.isEnabled()
    page.format.setCurrentIndex(page.format.findData("jpg"))
    assert "transparência" in page.hint.text() and not page.run_button.isEnabled()


def test_phone_hdr_is_warned_before_starting(loop, page, tmp_path, monkeypatch):
    info = logic.ImageInfo(40, 30, "JPEG", False, (images.NOTE_HDR, images.NOTE_METADATA))
    monkeypatch.setattr(logic, "inspect", lambda _path: info)
    choose(loop, page, tmp_path / "foto.jpg")
    assert page.image_status.text() == images.NOTE_HDR
    assert page.image_notes.text() == images.NOTE_METADATA


def test_low_memory_is_said_before_starting(loop, page, ready, tmp_path, monkeypatch):
    choose(loop, page, photo(tmp_path))
    monkeypatch.setattr(logic, "available_memory", lambda: 1_000_000_000)
    page.start()
    assert page.job is None and "1,0 GB de memória" in page.status.text()


# -- modelos -----------------------------------------------------------------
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
    file = ModelFile("m.onnx", len(DATA), hashlib.sha256(DATA).hexdigest())
    monkeypatch.setattr(
        model,
        "MODELS",
        {name: dataclasses.replace(chosen, file=file) for name, chosen in model.MODELS.items()},
    )
    yield state
    state.go.set()
    httpd.shutdown()
    httpd.server_close()


def test_download_stops_and_continues(loop, server, page, context, monkeypatch):
    card = page.models
    parts = card.rows["maximo"]
    part = context.models_dir / "RealESRGAN_x4plus" / "m.onnx.part"
    parts.download.click()
    loop.run_until_complete(until(lambda: card._progress.done > 0 and part.is_file()))
    assert context.signal[0] == "busy" and not card.rows["rapido"].download.isEnabled()
    parts.stop.click()
    server.go.set()
    loop.run_until_complete(until(lambda: not card.downloading))
    assert "mantida" in card.message.text() and "pela metade" in parts.status.text()
    kept = part.stat().st_size
    assert 0 < kept < len(DATA)
    parts.download.click()
    loop.run_until_complete(until(lambda: not card.downloading))
    assert server.ranges == [None, f"bytes={kept}-"]
    assert "pronto" in parts.status.text() and page.models.has("maximo")
    assert not page.models.has("rapido") and context.signal is None
    monkeypatch.setattr(dialogs, "confirm", lambda *_: False)
    parts.remove.click()
    assert page.models.has("maximo")
    monkeypatch.setattr(dialogs, "confirm", lambda *_: True)
    parts.remove.click()
    assert not page.models.has("maximo")


def test_unexpected_error_keeps_paths_out(loop, page, monkeypatch, caplog):
    def broken(*_args):
        raise PermissionError(13, "negado", "C:/segredo")

    monkeypatch.setattr(model_card.model, "download", broken)
    with caplog.at_level(logging.DEBUG):
        page.models.start("rapido")
        loop.run_until_complete(until(lambda: not page.models.downloading))
    assert "segredo" not in page.models.message.text() + caplog.text
    assert "PermissionError" in caplog.text


# -- ampliação ---------------------------------------------------------------
def test_enlarges_compares_and_saves(loop, page, context, ready, tmp_path, monkeypatch):
    source = photo(tmp_path, size=(400, 300))
    before = source.read_bytes()
    choose(loop, page, source)
    page.run_button.click()
    assert page.job and context.signal[0] == "busy"
    assert not page.models.rows["rapido"].remove.isEnabled()
    loop.run_until_complete(until(lambda: page.job is None))
    assert "800 x 600" in page.status.text() and images.NOTE_METADATA in page.status.text()
    assert not page.save_button.isEnabled()  # a comparação ainda lê o arquivo
    loop.run_until_complete(until(lambda: not page.compare.busy))
    assert page.compare.before.pixmap().width() == page.compare.after.pixmap().width() == 340
    assert context.signal is None

    middle = page.compare.map.box
    page.compare.map.chosen.emit(0.0, 0.0)
    loop.run_until_complete(until(lambda: not page.compare.busy))
    assert middle[0] > 0 and page.compare.map.box[:2] == (0, 0)

    target = tmp_path / "saida.png"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *_a, **_k: str(target))
    assert page.save_button.artifact.name == "foto-2x.png"
    page.save_button.click()
    with Image.open(target) as image:
        assert image.size == (800, 600)
    assert source.read_bytes() == before and leftovers(context) == []


def test_card_is_passed_to_the_work(loop, page, context, ready, tmp_path, monkeypatch):
    asked = []

    def enlarge(_source, partial, *_args, gpu, **_options):
        asked.append(gpu)
        Image.new("RGB", (80, 60)).save(partial)
        return logic.Result(80, 60, (), gpu=gpu is not None)

    monkeypatch.setattr(logic, "enlarge", enlarge)
    monkeypatch.setattr(page.gpu, "chosen", lambda: tmp_path / "placa")
    choose(loop, page, photo(tmp_path))
    page.run_button.click()
    assert not page.gpu.box.isEnabled() and not page.gpu.remove_button.isEnabled()
    loop.run_until_complete(until(lambda: page.job is None))
    assert asked == [tmp_path / "placa"] and "na placa de vídeo" in page.status.text()
    assert page.gpu.box.isEnabled()
    loop.run_until_complete(until(lambda: not page.compare.busy))


def test_map_follows_the_keyboard(qtbot, page):
    asked = []
    page.compare.map.chosen.connect(lambda x, y: asked.append((x, y)))
    page.compare.map.box = (0.25, 0.25, 0.75, 0.75)
    qtbot.keyClick(page.compare.map, Qt.Key.Key_Left)
    qtbot.keyClick(page.compare.map, Qt.Key.Key_Down)
    assert asked == [(0.25, 0.5), (0.5, 0.75)]


def test_cancel_ends_the_process(loop, page, context, ready, tmp_path, monkeypatch):
    use(monkeypatch, stuck_process)
    choose(loop, page, photo(tmp_path))
    page.start()
    loop.run_until_complete(until(lambda: "25%" in page.status.text()))
    assert "Falta cerca de 4 min" in page.status.text() and page.bar.value() == 250
    page.cancel_button.click()
    loop.run_until_complete(until(lambda: page.job is None, 5))
    assert "Nada foi gerado" in page.status.text() and page.run_button.isEnabled()
    assert multiprocessing.active_children() == [] and leftovers(context) == []


def test_other_image_drops_the_work_and_the_result(
    loop, page, context, ready, tmp_path, monkeypatch
):
    first, second = photo(tmp_path, "a.png"), photo(tmp_path, "b.png", (50, 20))
    choose(loop, page, first)
    page.start()
    loop.run_until_complete(until(lambda: page.job is None and not page.compare.busy))
    assert len(leftovers(context)) == 1
    choose(loop, page, second)
    assert leftovers(context) == [] and page.save_card.isHidden() and page.compare.isHidden()

    use(monkeypatch, stuck_process)
    page.start()
    task = page.task
    loop.run_until_complete(until(lambda: "25%" in page.status.text()))
    choose(loop, page, first)
    assert page.job is None and "40 x 30" in page.file_label.text()
    loop.run_until_complete(until(task.done, 5))
    loop.run_until_complete(asyncio.sleep(0))
    assert page.status.text() == "" and leftovers(context) == []
    assert multiprocessing.active_children() == []


@pytest.mark.parametrize("how", ["fechar a tela", "cancelar as tarefas"])
def test_closing_ends_the_process(loop, page, context, ready, tmp_path, monkeypatch, how):
    use(monkeypatch, stuck_process)
    choose(loop, page, photo(tmp_path))
    page.start()
    task = page.task
    loop.run_until_complete(until(lambda: "25%" in page.status.text()))
    if how == "fechar a tela":
        page.shutdown()
        loop.run_until_complete(until(task.done, 5))
    else:
        loop.run_until_complete(context.cancel_tasks())
    assert multiprocessing.active_children() == [] and leftovers(context) == []


def test_errors(loop, page, ready, tmp_path, monkeypatch, caplog):
    choose(loop, page, photo(tmp_path))
    for error, shown in (
        (logic.UpscaleError("Faltou memória."), "Faltou memória."),
        (RuntimeError("C:/segredo"), "Erro inesperado"),
    ):

        def broken(*_args, _error=error, **_options):
            raise _error

        monkeypatch.setattr(logic, "enlarge", broken)
        with caplog.at_level(logging.DEBUG):
            page.start()
            loop.run_until_complete(until(lambda: page.job is None))
        assert shown in page.status.text() and page.run_button.isEnabled()
    assert "segredo" not in caplog.text + page.status.text()


@pytest.mark.parametrize(
    "seconds, text", [(0.2, "5 s"), (31, "35 s"), (89, "90 s"), (91, "2 min"), (905, "16 min")]
)
def test_time_is_rounded(seconds, text):
    assert ui.about(seconds) == f"cerca de {text}"


def test_inside_the_app(qtbot, tool_context, loop, tmp_path, monkeypatch):
    """O resultado espera na área temporária do app e sai de lá ao trocar a imagem."""
    monkeypatch.setattr(logic, "available_memory", lambda: 8_000_000_000)
    context = tool_context("ampliar_imagem")
    page = context.app.registry.page_class("ampliar_imagem")(context)
    qtbot.addWidget(page)
    monkeypatch.setattr(page.models, "has", lambda _quality: True)
    monkeypatch.setattr(model, "locate", lambda *_: tmp_path)
    use(monkeypatch, fake_process)
    source = photo(tmp_path)
    choose(loop, page, source)
    page.start()
    loop.run_until_complete(until(lambda: page.job is None and not page.compare.busy))
    assert context.app.trash.count_pending() == 1
    assert page.save_button.artifact.name == "foto-2x.png"
    choose(loop, page, source)
    assert context.app.trash.count_pending() == 0
    assert not context.app.hub.signals
    page.shutdown()
