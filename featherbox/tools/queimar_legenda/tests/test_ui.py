"""Tela dentro do app, com vídeo e legenda gerados na hora; sem o ffmpeg, são pulados."""

import asyncio
import hashlib
import logging
import subprocess
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from featherbox_kit import media

from .. import logic, ui

try:
    TOOLS = logic.check_support()
except logic.BurnError:
    TOOLS = None
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")

SRT = (
    "1\n00:00:01,000 --> 00:00:02,000\nPrimeira ação\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSegunda fala, bem mais comprida\n"
)
ASS = (
    "[Script Info]\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
    "Style: Default,Arial,40,&H00FFFFFF,8\n\n[Events]\n"
    "Format: Start, End, Text\nDialogue: 0:00:01.00,0:00:02.00,Ação\n"
)


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    path = tmp_path_factory.mktemp("video") / "aula.mp4"
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y"]
    command += ["-f", "lavfi", "-i", "color=c=gray:s=640x360:r=10:d=5"]
    command += ["-f", "lavfi", "-i", "sine=d=5", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True)
    return path


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "pasta d'água, [x] ção"
    path.mkdir()
    return path


@pytest.fixture
def files(folder, source):
    """Vídeo e legenda de mesmo nome, numa pasta de nome difícil."""
    video, text = folder / "aula, d'água [1] ção.mp4", folder / "aula, d'água [1] ção.srt"
    video.write_bytes(source.read_bytes())
    text.write_text(SRT, "utf-8")
    return video, text


@pytest.fixture
def context(tool_context):
    return tool_context("queimar_legenda")


@pytest.fixture
def page(qtbot, context, monkeypatch):
    monkeypatch.setattr(ui, "_WAIT", 20)
    page = ui.BurnPage(context)
    qtbot.addWidget(page)
    page.resize(900, 1100)
    yield page
    page.shutdown()


async def until(condition, limit=30.0):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "não terminou"
        QApplication.processEvents()
        await asyncio.sleep(0.01)


def write(path, content, encoding="utf-8"):
    path.write_bytes(content.encode(encoding))
    return path


async def choose(page, *paths):
    page.open_files(list(paths))
    await until(lambda: page._seen)


def fake_preview(monkeypatch, page, answer):
    """Troca o desenho por ``answer(estilo, instante, cancelamento)``."""
    page.tools = media.Tools("ffmpeg", "ffprobe")
    monkeypatch.setattr(
        logic,
        "preview",
        lambda video, subtitle, style, seconds, folder, *, tools, cancel: answer(
            style, seconds, cancel
        ),
    )


# -- arquivos --
def test_video_and_subtitle_together(page, tmp_path):
    video = write(tmp_path / "a.mp4", "")
    text = write(tmp_path / "b.srt", SRT, "cp1252")

    async def scenario():
        page.open_files([text, video])
        await until(lambda: page.subtitle)

    asyncio.run(scenario())
    assert page.video == video and "a.mp4" in page.video_label.text()
    label = page.subtitle_label.text()
    assert "b.srt" in label and "SRT, 2 falas, texto em Windows-1252" in label


def test_subtitle_with_the_same_name_is_only_suggested(page, tmp_path):
    video, text = write(tmp_path / "a & b.mp4", ""), write(tmp_path / "a & b.srt", SRT)

    async def scenario():
        page.open_files([video])
        await until(lambda: not page.suggest.isHidden())
        assert page.suggest.text() == "Usar a && b.srt" and page.subtitle is None
        page.suggest.click()
        await until(lambda: page.subtitle)

    asyncio.run(scenario())
    assert page.subtitle_path == text and page.suggest.isHidden()


def test_old_and_cancelled_readings_are_thrown_away(page, monkeypatch, tmp_path):
    gate, real = threading.Event(), logic.read_subtitle
    old, new = write(tmp_path / "velha.srt", SRT), write(tmp_path / "nova.vtt", "WEBVTT\n\n" + SRT)
    finished = []

    def slow(path):
        if path == old:
            gate.wait(5)
        finished.append(path)
        return real(path)

    monkeypatch.setattr(logic, "read_subtitle", slow)

    async def scenario():
        page.open_files([old])
        assert "Lendo" in page.read_status.text() and not page.stop_reading.isHidden()
        page.open_files([new])
        await until(lambda: page.subtitle)
        page.open_files([old])
        page.stop_reading.click()
        gate.set()
        await until(lambda: finished.count(old) == 2)
        await asyncio.sleep(0.05)
        assert page.subtitle is None and page.read_status.text() == "Leitura cancelada."

    asyncio.run(scenario())


def test_bad_subtitle_and_unexpected_error(page, monkeypatch, tmp_path, caplog):
    async def scenario():
        page.open_files([write(tmp_path / "a.srt", "nada")])
        await until(lambda: "nenhuma fala" in page.read_status.text())

        def broken(path):
            raise RuntimeError(str(path))

        monkeypatch.setattr(logic, "read_subtitle", broken)
        page.open_files([tmp_path / "segredo.srt"])
        await until(lambda: "Erro inesperado" in page.read_status.text())

    with caplog.at_level(logging.DEBUG):
        asyncio.run(scenario())
    assert "RuntimeError" in caplog.text and "segredo" not in caplog.text


def test_missing_libass_is_explained(page, monkeypatch):
    monkeypatch.setattr(media, "find_tools", lambda: media.Tools("ffmpeg", "ffprobe"))
    monkeypatch.setattr(media, "has_filter", lambda *_: False)

    async def scenario():
        page.show()
        await until(lambda: not page.retry.isHidden())
        assert "libass" in page.support.text() and media.INSTALL_FFMPEG in page.support.text()
        monkeypatch.setattr(media, "has_filter", lambda *_: True)
        page.retry.click()
        await until(lambda: page.tools)
        assert page.support.isHidden() and page.retry.isHidden()

    asyncio.run(scenario())


# -- estilo --
def test_ass_keeps_its_own_style_unless_asked(page, tmp_path):
    async def scenario():
        page.open_files([write(tmp_path / "a.ass", ASS)])
        await until(lambda: page.subtitle)
        assert not page.keep.isHidden() and page.keep.isChecked()
        assert page.choices.isHidden()
        page.keep.click()
        assert not page.choices.isHidden() and not page.style_chosen().keep_original
        page.open_files([write(tmp_path / "a.srt", SRT)])
        await until(lambda: page.subtitle)
        assert page.keep.isHidden() and not page.choices.isHidden()

    asyncio.run(scenario())


def test_style_choices(page):
    assert page.style_chosen() == logic.Style()
    page.size_box.setValue(8)
    page.apply_params({"posicao": "topo", "outro": 1})
    page.apply_params({"posicao": "meio"})
    assert page.style_chosen() == logic.Style(size=8, position="topo")
    assert "8,0% dá letras de 86 pixels" in page.example.text()


def test_font_list_leaves_out_what_does_not_serve(page, monkeypatch):
    symbol, latin = ui.QFontDatabase.WritingSystem.Symbol, ui.QFontDatabase.WritingSystem.Latin

    class Fonts:
        WritingSystem = ui.QFontDatabase.WritingSystem
        families = staticmethod(
            lambda: ["Arial", "Noto Sans", "@Vertical", "Wingdings", "Do sistema", "a{b}", "Zeta"]
        )
        isPrivateFamily = staticmethod(lambda name: name == "Do sistema")  # noqa: N815
        writingSystems = staticmethod(  # noqa: N815
            lambda name: [symbol] if name == "Wingdings" else [latin, symbol]
        )

    monkeypatch.setattr(ui, "QFontDatabase", Fonts)

    async def scenario():
        page.show()
        await until(lambda: page.font_box.count() == 3 and not page._font_timer.isActive())

    asyncio.run(scenario())
    names = [page.font_box.itemData(n) for n in range(3)]
    assert names == ["Noto Sans", "Arial", "Zeta"]
    assert page.font_box.itemText(0) == "Noto Sans (acompanha a ferramenta)"


# -- prévia --
@needs_ffmpeg
def test_preview_follows_the_line_and_the_style(page, files, monkeypatch):
    asked, real = [], logic.preview
    monkeypatch.setattr(
        logic, "preview", lambda *a, **k: asked.append((a[2], a[3])) or real(*a, **k)
    )

    async def scenario():
        await choose(page, *files)
        assert asked == [(logic.Style(), 1.5)] and "Fala 1 de 2" in page.cue_label.text()
        assert not page.previous.isEnabled() and page.notes.isHidden()
        size = page.picture.pixmap().deviceIndependentSize()  # inteira, sem corte
        assert (size.width(), size.height()) == (640, 360)
        first = page.picture.pixmap().toImage()

        page.next.click()
        await until(lambda: page._looking is None and not page._wait.isActive())
        assert asked[1:] == [(logic.Style(), 3.5)] and not page.next.isEnabled()
        assert page.picture.pixmap().toImage() != first

        page.previous.click()
        page.size_box.setValue(9)
        page.apply_params({"posicao": "topo"})
        assert not page._seen
        await until(lambda: page._seen)
        assert asked[2:] == [(logic.Style(size=9, position="topo"), 1.5)]  # três mudanças, uma vez
        assert page.picture.pixmap().toImage() != first

    asyncio.run(scenario())


@needs_ffmpeg
def test_wide_word_and_missing_font_are_told_before_saving(page, files):
    write(files[1], SRT.replace("Segunda", "W" * 80))

    async def scenario():
        await choose(page, *files)
        assert "palavra mais larga que a imagem" in page.notes.text()
        page.font_box.addItem("x", "Fonte Que Não Existe")
        page.font_box.setCurrentIndex(page.font_box.count() - 1)
        await until(lambda: page._seen)
        assert "não foi encontrada" in page.notes.text()

    asyncio.run(scenario())


def test_late_previews_are_thrown_away(page, monkeypatch, tmp_path):
    gate, cancels = threading.Event(), []

    def answer(style, seconds, cancel):
        cancels.append(cancel)
        if style.size == 5.5:
            gate.wait(5)
        raise logic.BurnError(f"tamanho {style.size}")

    fake_preview(monkeypatch, page, answer)

    async def scenario():
        page.open_files([write(tmp_path / "a.mp4", ""), write(tmp_path / "a.srt", SRT)])
        await until(lambda: cancels)
        page.size_box.setValue(7)
        assert cancels[0].is_set()
        await until(lambda: page.look_status.text() == "tamanho 7.0")
        gate.set()
        await asyncio.sleep(0.1)
        assert page.look_status.text() == "tamanho 7.0" and not page._seen
        assert not page.look_again.isHidden()

    asyncio.run(scenario())


@pytest.mark.parametrize("closing", [False, True])
def test_cancel_the_preview(page, context, monkeypatch, tmp_path, closing):
    cancels, ended = [], []

    def answer(style, seconds, cancel):
        cancels.append(cancel)
        cancel.wait(5)
        ended.append(True)
        raise logic.Cancelled("Operação cancelada.")

    fake_preview(monkeypatch, page, answer)

    async def scenario():
        page.open_files([write(tmp_path / "a.mp4", ""), write(tmp_path / "a.srt", SRT)])
        await until(lambda: cancels)
        page.shutdown() if closing else page.stop_looking.click()
        await until(lambda: ended)
        await asyncio.sleep(0.05)
        if not closing:
            assert page.look_status.text() == "Prévia cancelada."
        assert not list(context.files._trash.temp_root.glob("*queimar_legenda*"))

    asyncio.run(scenario())


# -- gravação --
def save_as(monkeypatch, path):
    asked = []
    monkeypatch.setattr(
        ui.dialogs, "ask_save_path", lambda _, name: asked.append(name) or str(path or "")
    )
    return asked


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def leftovers(context):
    root = context.files._trash.temp_root
    return [*context.files.pending(), *root.glob("*queimar_legenda*")]


@needs_ffmpeg
def test_whole_path_with_hard_names(page, context, files, folder, monkeypatch):
    video, text = files
    before = digest(video), digest(text)
    target = folder / "saída, d'água [2].mkv"
    asked, used, real = save_as(monkeypatch, target), [], logic.burn
    monkeypatch.setattr(
        logic, "burn", lambda *a, **k: used.append((a[1:3], k["quality"])) or real(*a, **k)
    )

    threads, run_program = [], media.run_program

    def watched(*args, **options):
        threads.append(threading.current_thread())
        return run_program(*args, **options)

    monkeypatch.setattr(media, "run_program", watched)

    async def scenario():
        assert not page.burn_button.isEnabled()
        page.size_box.setValue(8)
        await choose(page, *files)
        page.quality_box.setCurrentIndex(2)
        page.format_box.setCurrentIndex(1)
        page.burn_button.click()
        assert not page.burn_button.isEnabled() and not page.next.isEnabled()
        assert not page.cancel_button.isHidden()
        assert not page.drop.isEnabled() and not page.style_card.isEnabled()
        await until(lambda: not page.task)

    asyncio.run(scenario())
    assert threads and threading.main_thread() not in threads  # a tela nunca espera o ffmpeg
    assert asked == ["aula, d'água [1] ção (com legenda).mkv"]
    assert used == [((page.subtitle, logic.Style(size=8)), "baixa")]
    assert str(target) in page.status.text() and page.bar.isHidden()
    info = media.probe(TOOLS, target)
    assert abs(info.duration - 5) < 0.2 and [s.codec for s in info.streams] == ["h264", "aac"]
    assert sorted(folder.iterdir()) == sorted([video, text, target])
    assert (digest(video), digest(text)) == before and leftovers(context) == []


@needs_ffmpeg
def test_refused_destinations(page, files, folder, monkeypatch):
    before = [digest(path) for path in files]

    async def scenario():
        await choose(page, *files)
        for target, reason in (
            (None, ""),
            (files[0], "nunca são alterados"),
            (files[1], "nunca são alterados"),
            (folder / "a.avi", ".mp4 ou .mkv"),
        ):
            save_as(monkeypatch, target)
            page.burn_button.click()
            assert page.task is None and reason in page.status.text()

    asyncio.run(scenario())
    assert [digest(path) for path in files] == before and len(list(folder.iterdir())) == 2


@needs_ffmpeg
def test_progress_and_failure(page, context, files, folder, monkeypatch):
    save_as(monkeypatch, folder / "a.mp4")
    gate = threading.Event()

    def broken(video, subtitle, style, partial, work, *, status, **options):
        partial.write_bytes(b"pela metade")
        status.stage, status.fraction = "Gravando a legenda", 0.42
        gate.wait(5)
        raise logic.BurnError("O disco está cheio.")

    monkeypatch.setattr(logic, "burn", broken)

    async def scenario():
        await choose(page, *files)
        page.burn_button.click()
        await until(lambda: "Gravando a legenda… 42%" in page.status.text())
        assert (page.bar.value(), page.bar.maximum()) == (420, 1000)
        gate.set()
        await until(lambda: not page.task)

    asyncio.run(scenario())
    assert page.status.text() == "O disco está cheio." and page.burn_button.isEnabled()
    assert sorted(folder.iterdir()) == sorted(files) and leftovers(context) == []


@needs_ffmpeg
@pytest.mark.parametrize("closing", [False, True])
def test_stop_the_burn(page, context, files, folder, monkeypatch, closing):
    old = write(folder / "antigo.mp4", "fica como estava")
    save_as(monkeypatch, old)
    real, running = media.run, []

    def slow(tools, arguments, **options):
        # Em tempo real, para dar tempo de cancelar com o ffmpeg trabalhando.
        running.append(True)
        try:
            return real(tools, ["-re", *arguments], **options)
        finally:
            running.pop()

    async def scenario():
        await choose(page, *files)
        monkeypatch.setattr(logic.media, "run", slow)
        page.burn_button.click()
        await until(lambda: list(folder.glob(".parcial-*")))  # o ffmpeg já está gravando
        started = time.monotonic()
        page.shutdown() if closing else page.cancel_button.click()
        await until(lambda: not running and not page.task)
        assert time.monotonic() - started < 5

    asyncio.run(scenario())
    assert "cancelada" in page.status.text()
    assert sorted(folder.iterdir()) == sorted([*files, old]) and leftovers(context) == []
    assert old.read_text("utf-8") == "fica como estava"


# -- placa de vídeo --
@needs_ffmpeg
@pytest.mark.parametrize("maker", ["NVIDIA", ""])
def test_video_card_is_off_until_the_person_turns_it_on(page, files, folder, monkeypatch, maker):
    from featherbox_kit import h264
    from featherbox_kit.qt import hardware_option

    hardware = h264.Hardware("h264_nvenc", maker) if maker else h264.Hardware()
    monkeypatch.setattr(hardware_option, "find_program", lambda name: "C:/ffmpeg.exe")
    monkeypatch.setattr(h264, "detect", lambda ffmpeg: hardware)
    save_as(monkeypatch, folder / "a.mp4")
    asked = []

    def fake(video, subtitle, style, partial, work, *, gpu, **options):
        asked.append(gpu)
        partial.write_bytes(b"x")
        return logic.Result(partial, 5.0, (h264.FELL_BACK,))

    monkeypatch.setattr(logic, "burn", fake)

    async def burn():
        page.burn_button.click()
        await until(lambda: not page.task)

    async def scenario():
        assert not page.gpu.box.isChecked() and not page.gpu.box.isEnabled()
        await choose(page, *files)
        await until(lambda: page.gpu.note.text() != h264.CHECKING)
        assert not page.gpu.box.isChecked()  # o teste passar não liga a opção
        await burn()
        page.gpu.box.setChecked(True)
        await burn()
        assert h264.FELL_BACK in page.status.text()  # o aviso aparece junto do resultado

    asyncio.run(scenario())
    assert asked == [False, bool(maker)]
    assert page.gpu.box.isEnabled() == bool(maker)
    expected = "arquivo costuma sair maior" if maker else "Indisponível"
    assert expected in page.gpu.note.text()
    (folder / "a.mp4").unlink()
