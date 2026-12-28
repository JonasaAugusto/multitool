"""Tela do conversor dentro do app."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.qt.host import StandaloneContext

from ..ui import ConverterPage
from .test_logic import image
from .test_media import FFMPEG, media_file


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def _finish(loop, task):
    loop.run_until_complete(asyncio.wait([task], timeout=90))
    loop.run_until_complete(asyncio.sleep(0))


def make_page(qtbot, tool_context):
    ctx = tool_context("conversor")
    page = ctx.app.registry.page_class("conversor")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def test_page_preconfigured_by_search(qtbot, tool_context, tmp_path):
    _, page = make_page(qtbot, tool_context)
    page.apply_params({"origem": "foto", "destino": "pdf", "intruso": 1})
    assert page.target.currentData() == "pdf"
    assert ".jpg" in page.drop.extensions and ".mp4" not in page.drop.extensions
    assert "imagem → PDF" in page.preset.text()
    page.set_sources([image(tmp_path / "a.jpg")])
    assert page.target.currentData() == "pdf" and page.run_button.isEnabled()

    page.apply_params({"origem": "mp4", "destino": "mp3"})
    assert page.sources == [] and page.drop.extensions == (".mp4",)
    assert page.target.currentData() == "mp3"
    page.apply_params({"origem": "video", "destino": "audio", "modo": "converter"})
    assert page.target.currentData() == "mp3"
    page.apply_params({"modo": "compactar", "origem": "imagem", "qualidade": "baixa"})
    assert page.mode.currentData() == "compactar" and page.quality.currentData() == "baixa"
    page.apply_params({"origem": "nada", "destino": 5})
    assert page.preset.text() == ""


def test_page_converts_and_saves(qtbot, tool_context, tmp_path, monkeypatch, loop):
    from featherbox.ui import dialogs

    ctx, page = make_page(qtbot, tool_context)
    source = image(tmp_path / "foto.png")
    page.apply_params({"origem": "imagem", "destino": "pdf"})
    page.set_sources([source])
    page.start()
    _finish(loop, page.task)
    assert ctx.app.trash.count_pending() == 1, page.status.text()
    assert page.save_button.artifact.name == "foto.pdf"
    assert source.is_file()
    assert not list(ctx.app.paths.temp.iterdir())
    assert not ctx.app.hub.signals
    target = tmp_path / "saida" / "foto.pdf"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target and target.is_file()


def test_page_shows_error(qtbot, tool_context, tmp_path, loop):
    ctx, page = make_page(qtbot, tool_context)
    broken = tmp_path / "x.png"
    broken.write_bytes(b"lixo")
    page.set_sources([broken])
    page.start()
    _finish(loop, page.task)
    assert "corrompida" in page.status.text()
    assert ctx.app.trash.count_pending() == 0 and not list(ctx.app.paths.temp.iterdir())
    docs = tmp_path / "a.txt"
    docs.write_text("a")
    sound = tmp_path / "a.mp3"
    sound.write_bytes(b"a")
    page.set_sources([sound, docs])
    assert not page.run_button.isEnabled() and "em comum" in page.hint.text()


def test_opening_the_page_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.conversor.ui; "
        "print([m for m in ('PIL','pypdf','pypdfium2','docx','reportlab','markdown_it') "
        "if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[4],
    )
    assert result.stdout.strip() == "[]", result.stderr


@pytest.mark.parametrize("name,target", [("foto.png", "pdf"), ("tom.wav", "mp3")])
def test_page_converts_and_saves_outside_the_app(qtbot, tmp_path, loop, name, target):
    context = StandaloneContext("conversor")
    page = ConverterPage(context)
    qtbot.addWidget(page)
    source = tmp_path / name
    if target == "mp3":
        if not FFMPEG:
            pytest.skip("ffmpeg não instalado")
        media_file(source, video=False)
    else:
        image(source)
    page.apply_params({"destino": target})
    page.set_sources([source])
    page.start()
    _finish(loop, page.task)
    assert "Pronto" in page.status.text(), page.status.text()
    saved = context.files.save_to(page.save_button.artifact.id, tmp_path / f"s.{target}")
    assert saved.stat().st_size > 0 and source.is_file()
    page.shutdown()
    context.close()


def test_video_card_option_is_off_and_only_for_h264(qtbot, tool_context, tmp_path, monkeypatch):
    from featherbox_kit import h264
    from featherbox_kit.qt import hardware_option

    monkeypatch.setattr(hardware_option, "find_program", lambda name: "C:/ffmpeg.exe")
    monkeypatch.setattr(h264, "detect", lambda ffmpeg: h264.Hardware("h264_nvenc", "NVIDIA"))
    monkeypatch.setattr("featherbox.tools.conversor.media.find_program", lambda name: "ffmpeg")
    _, page = make_page(qtbot, tool_context)
    video = tmp_path / "aula.mkv"
    video.write_bytes(b"x")
    assert page.gpu.isHidden()  # sem arquivo, não há o que oferecer
    page.set_sources([video])
    page.target.setCurrentIndex(page.target.findData("mp4"))
    page._target_chosen(0)
    assert not page.gpu.isHidden() and not page.gpu.box.isEnabled()  # ainda não testada
    assert not page.gpu.box.isChecked() and page._job().gpu is False

    async def wait():
        page._refresh()  # com a janela em execução, o teste da placa começa
        while not page.gpu.box.isEnabled():
            await asyncio.sleep(0.01)

    asyncio.run(asyncio.wait_for(wait(), 10))
    assert not page.gpu.box.isChecked() and page._job().gpu is False  # só muda pela pessoa
    assert "arquivo costuma sair maior" in page.gpu.note.text()
    page.gpu.box.setChecked(True)
    assert page._job().gpu is True
    page.target.setCurrentIndex(page.target.findData("webm"))
    page._target_chosen(0)
    assert page.gpu.isHidden() and page._job().gpu is False  # VP9 não usa a placa
    page.set_sources([image(tmp_path / "a.png")])
    assert page.gpu.isHidden() and page._job().gpu is False


def test_video_card_option_explains_when_there_is_no_card(
    qtbot, tool_context, tmp_path, monkeypatch
):
    from featherbox_kit import h264
    from featherbox_kit.qt import hardware_option

    monkeypatch.setattr(hardware_option, "find_program", lambda name: "C:/ffmpeg.exe")
    monkeypatch.setattr(h264, "detect", lambda ffmpeg: h264.Hardware())
    monkeypatch.setattr("featherbox.tools.conversor.media.find_program", lambda name: "ffmpeg")
    _, page = make_page(qtbot, tool_context)
    video = tmp_path / "aula.mkv"
    video.write_bytes(b"x")
    page.apply_params({"destino": "mp4"})

    async def wait():
        page.set_sources([video])
        while page.gpu.note.text() == h264.CHECKING:
            await asyncio.sleep(0.01)

    asyncio.run(asyncio.wait_for(wait(), 10))
    assert not page.gpu.isHidden() and not page.gpu.box.isEnabled()
    assert page.gpu.note.text() == h264.NO_HARDWARE
    page.gpu.box.setChecked(True)
    assert page._job().gpu is False
