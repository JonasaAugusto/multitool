import asyncio

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import ui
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
