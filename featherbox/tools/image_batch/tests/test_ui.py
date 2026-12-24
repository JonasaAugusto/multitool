import asyncio
import multiprocessing
import threading
import time
import zipfile

import pytest

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import background, logic, ui
from .test_background import BEST, CONTENT, MODEL, reads_all, without_subject
from .test_logic import _image, _load


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("image_batch")
    page = ctx.app.registry.page_class("image_batch")(ctx)
    qtbot.addWidget(page)
    page.process_all()
    assert "Adicione" in page.status.text()
    first, second = _image(tmp_path / "a.png"), _image(tmp_path / "b.png")
    page.add_files([first, second, first])
    assert page.files.count() == 2
    page.apply_params({"largura": 100, "formato": "jpg", "marca": "teste"})
    page.show_preview()
    wait()
    assert "100 x 50" in page.status.text() and ctx.app.trash.count_pending() == 0
    page.process_all()
    wait()
    assert page.save.artifact.name.endswith(".zip") and ctx.app.trash.count_pending() == 1

    # uma só imagem: sai a própria imagem, e o original não pode ser sobrescrito
    page.clear_files()
    page.add_files([first])
    page.format.setCurrentIndex(0)
    page.process_all()
    wait()
    assert page.save.artifact.name == "a_editado.png"
    before, refused = first.read_bytes(), []
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(first).upper())
    monkeypatch.setattr(dialogs, "error", lambda *a: refused.append(a))
    page.save.click()
    assert refused and first.read_bytes() == before
    target = tmp_path / "saida.png"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and _load(target.read_bytes()).size == (100, 50)
    assert not list(ctx.app.trash.temp_root.iterdir())
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def test_page_outside_the_app(qtbot, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    ctx = StandaloneContext("image_batch")
    page = ui.ImageBatchPage(ctx)
    qtbot.addWidget(page)
    source = _image(tmp_path / "a.png")
    before = source.read_bytes()
    page.add_files([source])
    page.apply_params({"largura": 100})
    page.process_all()
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))

    shown = []
    monkeypatch.setattr(dialogs, "error", lambda *a: shown.append(a[1]))
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(source))
    assert page.save.save() is None and source.read_bytes() == before
    target = tmp_path / "saida.png"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and _load(target.read_bytes()).size == (100, 50)
    ctx.files.discard(page.save.artifact.id)
    assert page.save.save() is None  # o contexto avulso responde com FileError
    assert shown == ["Escolha outro nome", "Não foi possível salvar"]
    ctx.close()
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


class _Screen:
    """A tela fora do app, com o laço que ela usa."""

    def __init__(self, qtbot, tmp_path):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ctx = StandaloneContext("image_batch", models_dir=tmp_path / "modelos")
        self.page = ui.ImageBatchPage(self.ctx)
        qtbot.addWidget(self.page)

    def wait(self, task=None):
        self.loop.run_until_complete(asyncio.wait([task or self.page.task], timeout=60))
        self.loop.run_until_complete(asyncio.sleep(0))

    def until(self, condition):
        async def poll():
            while not condition():
                await asyncio.sleep(0.02)

        self.loop.run_until_complete(asyncio.wait_for(poll(), 60))

    def problems(self):
        return [self.page.problems.item(i).text() for i in range(self.page.problems.count())]

    def close(self):
        self.page.shutdown()
        self.loop.run_until_complete(self.ctx.cancel_tasks())
        self.ctx.close()
        self.loop.run_until_complete(self.loop.shutdown_default_executor())
        self.loop.close()
        asyncio.set_event_loop(None)


@pytest.fixture
def screen(qtbot, tmp_path):
    screen = _Screen(qtbot, tmp_path)
    yield screen
    screen.close()


def test_every_failure_is_listed_and_the_others_are_done(screen, tmp_path):
    bad = [tmp_path / f"ruim{i}.png" for i in range(12)]
    for path in bad:
        path.write_text("nada")
    page = screen.page
    page.add_files([*bad, _image(tmp_path / "a.png")])
    page.apply_params({"largura": 100})
    page.process_all()
    screen.wait()
    assert page.save.artifact is not None and "12 com erro" in page.status.text()
    assert [text.split(":")[0] for text in screen.problems()] == [p.name for p in bad]
    page.clear_files()
    page.add_files(bad[:2])
    assert not screen.problems() and page.save.artifact is None
    page.process_all()
    screen.wait()
    assert page.save.artifact is None and len(screen.problems()) == 2


@pytest.fixture
def slow(monkeypatch):
    """Segura a segunda imagem do lote até o teste liberar."""
    waiting, release = threading.Event(), threading.Event()
    process = logic.process

    def held(path, *args, **kwargs):
        if path.name == "b.png":
            waiting.set()
            release.wait(30)
        return process(path, *args, **kwargs)

    monkeypatch.setattr(logic, "process", held)
    yield waiting, release
    release.set()


def test_batch_shows_progress_and_can_be_cancelled(screen, tmp_path, slow):
    waiting, release = slow
    page = screen.page
    page.add_files([_image(tmp_path / name) for name in ("a.png", "b.png", "c.png")])
    page.apply_params({"largura": 100})
    page.process_all()
    screen.until(waiting.is_set)
    page._tick()
    assert (page.bar.value(), page.bar.maximum()) == (1, 3) and "1 de 3" in page.status.text()
    assert not page.stop_button.isHidden() and not page.run_button.isEnabled()
    page.stop_button.click()
    assert "Cancelando" in page.status.text()
    release.set()
    screen.wait()
    assert "Nada foi gerado" in page.status.text() and page.save.artifact is None
    assert page.stop_button.isHidden() and page.bar.isHidden() and page.run_button.isEnabled()
    assert not [p for p in screen.ctx.files.folder.rglob("*") if p.is_file()]


def test_leaving_during_the_batch_stops_it(screen, tmp_path, slow):
    waiting, release = slow
    page = screen.page
    page.add_files([_image(tmp_path / name) for name in ("a.png", "b.png")])
    page.apply_params({"largura": 100})
    page.process_all()
    screen.until(waiting.is_set)
    page.shutdown()
    release.set()
    screen.wait()
    assert page.job is None and page.save.artifact is None
    assert not [p for p in screen.ctx.files.folder.rglob("*") if p.is_file()]


# -- assunto e fundo ---------------------------------------------------------
def _choose(combo, value):
    combo.setCurrentIndex(combo.findData(value))


def stuck(messages, task):
    messages.put(("start", task["paths"][0]))
    time.sleep(120)


@pytest.fixture
def fake_models(monkeypatch):
    monkeypatch.setattr(background, "MODELS", {"rapido": MODEL, "melhor": BEST})
    monkeypatch.setattr(background, "worker", reads_all)


@pytest.fixture
def subject(fake_models, tmp_path, qtbot):
    """Tela com o modelo de mentira já baixado."""
    folder = tmp_path / "modelos" / "rapido"
    folder.mkdir(parents=True)
    (folder / MODEL.file.name).write_bytes(CONTENT)
    screen = _Screen(qtbot, tmp_path)
    yield screen
    screen.close()


def _processes(tmp_path):
    log = tmp_path / "processos.txt"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_nothing_is_downloaded_without_a_click(fake_models, screen, tmp_path, monkeypatch):
    asked = []

    def fake_fetch(folder, sources, progress, cancel):
        asked.append(folder.name)
        folder.mkdir(parents=True)
        (folder / MODEL.file.name).write_bytes(CONTENT)
        return folder

    monkeypatch.setattr(background, "fetch", fake_fetch)
    page = screen.page
    assert all(card.isHidden() for card in page.model_cards.values()) and page.missing.isHidden()
    page.add_files([_image(tmp_path / "a.png")])
    _choose(page.background, "transparent")
    _choose(page.model, "melhor")
    _choose(page.model, "rapido")
    card = page.model_cards["rapido"]
    assert not card.isHidden() and page.model_cards["melhor"].isHidden()
    assert "Falta baixar" in page.missing.text()
    for action in (page.show_preview, page.process_all):
        action()
        assert page.job is None and "Falta baixar" in page.status.text()
    assert not asked
    card.download_button.click()
    screen.until(lambda: card.ready)
    assert asked == ["rapido"] and page.missing.isHidden()


def test_transparent_photo_becomes_png_and_the_screen_says_it_first(subject, tmp_path):
    page = subject.page
    page.add_files([_image(tmp_path / "a.png")])
    _choose(page.background, "transparent")
    assert page.format_note.isHidden() and page.options().format == "keep"
    for name in ("b.jpg", "b.bmp", "b.gif"):
        page.add_files([_image(tmp_path / name)])
        assert "PNG" in page.format_note.text() and page.options().format == "png"
        page.files.setCurrentRow(1)
        page.remove_selected()
        assert page.format_note.isHidden()
    _choose(page.format, "jpg")
    assert not page.format_note.isHidden() and page.options().format == "png"
    _choose(page.format, "webp")
    assert page.format_note.isHidden() and page.options().format == "webp"
    _choose(page.format, "jpg")
    _choose(page.background, "color")
    assert page.format_note.isHidden() and page.options().format == "jpg"
    assert page.options().background == "#ffffff"


def test_preview_is_checkered_and_its_mask_is_reused(subject, tmp_path):
    page = subject.page
    photos = [_image(tmp_path / "a.jpg"), _image(tmp_path / "b.jpg")]
    before = [p.read_bytes() for p in photos]
    page.add_files(photos)
    _choose(page.background, "transparent")
    page.files.setCurrentRow(0)
    page.show_preview()
    subject.wait()
    assert "Prévia de a.jpg" in page.status.text() and page.save.artifact is None
    image = page.preview.pixmap().toImage()
    bottom = {image.pixelColor(x, image.height() - 5).name() for x in range(5, 60, 10)}
    assert bottom == {"#ffffff", "#c8c8c8"}
    page.show_preview()
    subject.wait()
    assert _processes(tmp_path) == 1  # a mesma imagem: a máscara estava na memória

    page.files.setCurrentRow(1)  # outra imagem: a prévia é refeita
    assert page.job is not None and page.preview.isHidden()
    subject.wait()
    assert "Prévia de b.jpg" in page.status.text() and _processes(tmp_path) == 2
    page.process_all()
    subject.wait()
    assert _processes(tmp_path) == 2 and "2 imagem(ns)" in page.status.text()
    with zipfile.ZipFile(subject.ctx.files.get(page.save.artifact.id).path) as archive:
        assert archive.namelist() == ["a_editado.png", "b_editado.png"]
        assert _load(archive.read("a_editado.png")).getpixel((200, 190))[3] == 0
    assert [p.read_bytes() for p in photos] == before


def test_changed_file_gets_a_new_mask(subject, tmp_path):
    page, photo = subject.page, _image(tmp_path / "a.png")
    page.add_files([photo])
    _choose(page.background, "color")
    page.show_preview()
    subject.wait()
    _image(photo, (300, 300))
    page.show_preview()
    subject.wait()
    assert "300 x 300" in page.status.text() and _processes(tmp_path) == 2


def test_images_without_subject_are_listed(subject, tmp_path, monkeypatch):
    monkeypatch.setattr(background, "worker", without_subject)
    page = subject.page
    page.add_files([_image(tmp_path / name) for name in ("a.png", "b.png", "c.png")])
    _choose(page.background, "color")
    page.process_all()
    subject.wait()
    assert "1 imagem(ns)" in page.status.text() and "2 com erro" in page.status.text()
    assert [text.partition(" A imagem")[0] for text in subject.problems()] == [
        "a.png: assunto não identificado.",
        "b.png: assunto não identificado.",
    ]
    with zipfile.ZipFile(subject.ctx.files.get(page.save.artifact.id).path) as archive:
        assert archive.namelist() == ["c_editado.png"]


@pytest.mark.parametrize("way", ["cancelar", "sair", "trocar"])
def test_stopping_ends_the_process(subject, tmp_path, monkeypatch, way):
    monkeypatch.setattr(background, "worker", stuck)
    page = subject.page
    page.add_files([_image(tmp_path / "a.png"), _image(tmp_path / "b.png")])
    _choose(page.background, "color")
    page.show_preview() if way == "trocar" else page.process_all()
    task = page.task
    subject.until(lambda: multiprocessing.active_children())
    if way == "cancelar":
        page.stop_button.click()
    elif way == "sair":
        page.shutdown()
    else:
        _choose(page.background, "transparent")
    started = time.monotonic()
    subject.wait(task)
    assert time.monotonic() - started < 10 and not multiprocessing.active_children()
    assert page.job is None and page.save.artifact is None and page.preview.isHidden()
    if way == "cancelar":
        assert "Nada foi gerado" in page.status.text()


def test_corrupted_model_says_how_to_fix(subject, tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(background, "MODELS", {"rapido": MODEL, "melhor": BEST})
    path = tmp_path / "modelos" / "rapido" / MODEL.file.name
    path.write_bytes(CONTENT[::-1])
    page = subject.page
    page.add_files([_image(tmp_path / "a.png")])
    _choose(page.background, "color")
    page.show_preview()
    subject.wait()
    assert "corrompido" in page.status.text() and "Remover modelo" in page.status.text()


def test_crop_around_the_subject(subject, tmp_path):
    page = subject.page
    page.add_files([_image(tmp_path / "a.png"), _image(tmp_path / "ruim.png")])
    assert not page.margin.isEnabled() and page.missing.isHidden()
    _choose(page.crop, "subject")
    assert page.margin.isEnabled() and page.aspect.isEnabled()
    assert not page.model_cards["rapido"].isHidden() and page.model.isEnabled()
    page.margin.setValue(0)
    page.show_preview()
    subject.wait()
    # o assunto é a metade de cima, 400 x 100: em 1:1 ele não cabe, e a tela avisa
    assert "200 x 200" in page.status.text() and "não cabe inteiro" in subject.problems()[0]
    page.aspect.setCurrentIndex(1)
    page.margin.setValue(12)
    assert page.options() == logic.Options(
        crop="subject", aspect=(4, 3), margin=12, resize="none", width=1920, height=1920, percent=50
    )
    page.process_all()
    subject.wait()
    assert subject.problems()[0] == "ruim.png: ilegível" and len(subject.problems()) == 2
    assert page.save.artifact is not None and "1 com erro" in page.status.text()
