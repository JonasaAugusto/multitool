import asyncio
import threading

import pytest

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import logic, ui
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
