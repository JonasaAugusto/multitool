"""Captura, seleção e editor com telas simuladas: nenhum teste lê a tela real."""

from __future__ import annotations

import asyncio

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from featherbox.ui import dialogs

from .. import editor, logic, overlay, render, screens, ui


def coded(width: int, height: int, blue: int = 7) -> Image.Image:
    """Cada pixel guarda a própria posição."""
    image = Image.new("RGB", (width, height))
    image.putdata(
        [(x % 256, y % 256, blue + x // 256) for y in range(height) for x in range(width)]
    )
    return image


class FakeScreen:
    """Como o QScreen no Windows: posição física e tamanho lógico."""

    def __init__(self, name: str, x: int, y: int, image: Image.Image, scale: float) -> None:
        self._name, self.image, self._scale = name, image, scale
        width, height = image.size
        self._area = QRect(x, y, round(width / scale), round(height / scale))

    def name(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return self._area

    def devicePixelRatio(self) -> float:  # noqa: N802
        return self._scale


@pytest.fixture(autouse=True)
def monitors(monkeypatch):
    """Dois monitores simulados, de escalas diferentes. Troque os itens da lista no teste."""
    fakes = [
        FakeScreen("A", 0, 0, coded(300, 200, 10), 1.0),
        FakeScreen("B", -240, 30, coded(240, 180, 90), 1.5),
    ]

    def grab(screen: FakeScreen) -> QPixmap:
        pixels = QPixmap.fromImage(screens.to_qimage(screen.image))
        pixels.setDevicePixelRatio(screen.devicePixelRatio())
        return pixels

    monkeypatch.setattr(screens, "qt_screens", lambda: fakes)
    monkeypatch.setattr(screens, "grab_pixels", grab)
    monkeypatch.setattr(
        screens,
        "windows_monitors",
        lambda: {(s.geometry().x(), s.geometry().y(), *s.image.size) for s in fakes},
    )
    return fakes


def same(first: Image.Image, second: Image.Image) -> bool:
    return first.size == second.size and first.tobytes() == second.tobytes()


def mouse(widget, kind: QEvent.Type, x: float, y: float, button=Qt.MouseButton.LeftButton) -> None:
    """Evento com posição fracionária, como o Windows envia em telas com escala."""
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    point = QPointF(x, y)
    event = QMouseEvent(kind, point, point, button, held, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


def drag(widget, x1: float, y1: float, x2: float, y2: float) -> None:
    mouse(widget, QEvent.Type.MouseButtonPress, x1, y1)
    mouse(widget, QEvent.Type.MouseMove, (x1 + x2) / 2, (y1 + y2) / 2)
    mouse(widget, QEvent.Type.MouseMove, x2, y2)
    mouse(widget, QEvent.Type.MouseButtonRelease, x2, y2)


# -- captura ----------------------------------------------------------------
def test_each_monitor_comes_in_physical_pixels(qtbot, monitors):
    parts = screens.grab_all()
    assert [screen.name for screen, _ in parts] == ["A", "B"]
    assert parts[1][0] == logic.Screen("B", -240, 30, 160, 120, 1.5)
    assert all(same(image, fake.image) for (_, image), fake in zip(parts, monitors, strict=True))


def test_width_that_needs_padding_keeps_every_pixel(qtbot, monitors):
    monitors[:] = [FakeScreen("A", 0, 0, coded(301, 7), 1.0)]
    assert same(screens.grab_all()[0][1], monitors[0].image)


def test_one_monitor_and_the_one_that_is_gone(qtbot, monitors):
    target = screens.available()[1]
    assert [screen.name for screen, _ in screens.grab_all(target)] == ["B"]
    del monitors[1]
    with pytest.raises(logic.CaptureError, match="desligado"):
        screens.grab_all(target)
    monitors.clear()
    with pytest.raises(logic.CaptureError, match="Nenhum monitor"):
        screens.grab_all()


def test_blocked_capture_is_reported(qtbot, monitors, monkeypatch):
    assert screens.is_blank(Image.new("RGB", (9, 9)))
    assert not screens.is_blank(monitors[0].image)
    monkeypatch.setattr(screens, "grab_pixels", lambda screen: QPixmap())
    with pytest.raises(logic.CaptureError, match="bloquear"):
        screens.grab_all()


def test_all_screens_are_joined_by_physical_position(qtbot, monitors):
    result = screens.join(screens.grab_all())
    assert result.size == (540, 210)
    assert same(result.crop((240, 0, 540, 200)), monitors[0].image)
    assert same(result.crop((0, 30, 240, 210)), monitors[1].image)


@pytest.mark.parametrize("windows", [None, set(), {(0, 0, 300, 200), (-160, 30, 240, 180)}])
def test_positions_not_confirmed_by_windows_are_refused(qtbot, monkeypatch, windows):
    parts = screens.grab_all()
    monkeypatch.setattr(screens, "windows_monitors", lambda: windows)
    with pytest.raises(logic.CaptureError, match="um monitor por vez"):
        screens.join(parts)
    assert screens.join(parts[:1]) is parts[0][1]


# -- seleção da região ------------------------------------------------------
@pytest.fixture
def select(qtbot):
    """Abre a seleção sobre as telas simuladas e guarda o que ela devolveu."""
    opened = []

    def start():
        parts = screens.grab_all()
        selector, result = overlay.Selector(parts), []
        selector.selected.connect(lambda info, area: result.append((dict(parts)[info], area)))
        selector.cancelled.connect(lambda: result.append(None))
        selector.show()
        opened.append(selector)
        return selector, list(selector.windows), result

    yield start
    for selector in opened:
        selector.close()


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("backwards", [False, True])
def test_dragged_region_is_the_exact_crop(qtbot, monitors, select, scale, backwards):
    source = coded(600, 450)
    monitors[:] = [FakeScreen("A", 0, 0, source, scale)]
    _, (window,), result = select()
    assert (window.width(), window.height()) == (600 / scale, 450 / scale)
    # o mouse anda em pixels físicos; a janela recebe a posição já dividida pela escala
    points = [value / scale for value in (33, 47, 301, 222)]
    drag(window, *(points[2:] + points[:2] if backwards else points))
    qtbot.keyClick(window, Qt.Key.Key_Return)
    ((image, area),) = result
    assert area == logic.Rect(33, 47, 268, 175)
    assert same(render.crop(image, area), source.crop((33, 47, 301, 222)))


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_drag_to_the_edges_takes_the_whole_screen(qtbot, monitors, select, scale):
    monitors[:] = [FakeScreen("A", 0, 0, coded(600, 450), scale)]
    _, (window,), result = select()
    drag(window, 0, 0, 599 / scale, 449 / scale)  # o mouse não passa do último pixel
    qtbot.keyClick(window, Qt.Key.Key_Enter)
    assert result[0][1] == logic.Rect(0, 0, 600, 450)


def test_two_monitors_use_their_own_scale_and_one_selection(qtbot, monitors, select):
    _, (first, second), result = select()
    assert (second.x(), second.y(), second.width()) == (-240, 30, 160)
    drag(first, 10, 10, 60, 60)
    drag(second, 20, 20, 60, 40)
    assert first.selection is None
    qtbot.keyClick(first, Qt.Key.Key_Return)  # o teclado pode estar no outro monitor
    ((image, area),) = result
    assert same(image, monitors[1].image) and area == logic.Rect(30, 30, 60, 30)


@pytest.mark.parametrize("how", ["esc", "direito", "alt+f4"])
def test_cancel_closes_every_window(qtbot, select, how):
    selector, windows, result = select()
    drag(windows[0], 10, 10, 60, 60)
    if how == "esc":
        qtbot.keyClick(windows[1], Qt.Key.Key_Escape)
    elif how == "direito":
        mouse(windows[1], QEvent.Type.MouseButtonPress, 5, 5, Qt.MouseButton.RightButton)
    else:
        windows[1].close()
    assert result == [None] and not selector.windows
    assert not any(window.isVisible() for window in windows)


def test_click_is_not_a_selection(qtbot, select):
    _, windows, result = select()
    drag(windows[0], 50, 50, 51, 51)
    qtbot.keyClick(windows[0], Qt.Key.Key_Return)
    assert not result and windows[0].isVisible()


def test_outside_the_selection_is_darker(qtbot, monitors, select):
    monitors[:] = [FakeScreen("A", 0, 0, Image.new("RGB", (400, 300), "white"), 1.0)]
    _, (window,), _ = select()
    drag(window, 100, 100, 300, 250)
    seen = window.grab().toImage()
    ratio = seen.devicePixelRatio()
    assert seen.pixelColor(round(150 * ratio), round(150 * ratio)).lightness() == 255
    assert seen.pixelColor(round(50 * ratio), round(50 * ratio)).lightness() < 150


# -- editor -----------------------------------------------------------------
@pytest.fixture
def edit(qtbot):
    """Editor com uma imagem de 800 x 400, mostrada com metade da largura."""
    page = editor.Editor()
    qtbot.addWidget(page)
    page.resize(400, 700)
    page.show()
    page.load(coded(800, 400))
    page.notices = []
    page.notice.connect(page.notices.append)
    assert page.canvas.width() < 800
    return page


def draw(page: editor.Editor, x1: int, y1: int, x2: int, y2: int) -> None:
    """Arrasto entre dois pontos dados em pixels da imagem."""
    factor = page.canvas.factor
    drag(page.canvas, *(value * factor for value in (x1, y1, x2, y2)))


def test_drag_becomes_pixels_of_the_image(edit):
    for tool in ("seta", "retangulo", "elipse", "tarja"):
        edit.choose(tool)
        draw(edit, 100.4, 60.4, 300.4, 200.4)
    arrow, box, ellipse, redaction = edit.items
    assert (arrow.x1, arrow.y1, arrow.x2, arrow.y2) == (100, 60, 300, 200)
    assert box.rect == ellipse.rect == redaction.rect == logic.Rect(100, 60, 201, 141)
    assert (box.kind, ellipse.kind) == ("retangulo", "elipse")
    # desenhar aos poucos dá o mesmo que desenhar tudo de uma vez
    assert same(edit.image, render.render(coded(800, 400), edit.items))


def test_options_reach_the_annotation(edit):
    edit.set_color("#00ff00")
    edit.line_width.setValue(9)
    draw(edit, 10, 10, 90, 90)
    edit.choose("texto")
    edit.text.setText("olá")
    edit.text_size.setValue(40)
    draw(edit, 200.4, 100.4, 200.4, 100.4)
    assert (edit.items[0].color, edit.items[0].width) == ("#00ff00", 9)
    assert edit.items[1] == logic.Text(200, 100, "olá", "#00ff00", 40)


def test_redaction_to_the_edge_leaves_nothing_uncovered(edit):
    edit.choose("tarja")
    canvas = edit.canvas
    drag(canvas, 0, 0, canvas.width() - 1, canvas.height() - 1)
    assert edit.items == (logic.Redaction(logic.Rect(0, 0, 800, 400)),)
    assert screens.is_blank(edit.image)


def test_redaction_reaches_the_edge_at_any_width(qtbot):
    """A largura mostrada passa por conta quebrada; nenhum tamanho pode deixar a borda à vista."""
    canvas = editor.Canvas()
    qtbot.addWidget(canvas)
    canvas.show()  # escondido, o Qt adia o ajuste de altura
    areas = []
    canvas.dragged.connect(lambda first, last, area: areas.append(area))
    for image in (Image.new("RGB", (800, 400)), Image.new("RGB", (1366, 768))):
        canvas.show_image(image)
        for width in range(200, 800):
            canvas.resize(width, canvas.height())
            drag(canvas, 0, 0, canvas.width() - 1, canvas.height() - 1)
            assert areas.pop() == logic.Rect(0, 0, *image.size), width


def test_redaction_that_covers_nothing_is_reported(edit):
    edit.choose("tarja")
    draw(edit, 900, 100, 990, 200)
    assert not edit.items and edit.missed_redaction and "não cobriu nada" in edit.notices[0]
    draw(edit, 100, 100, 200, 200)
    assert len(edit.items) == 1 and not edit.missed_redaction


def test_click_and_empty_text_change_nothing(edit):
    for tool in ("seta", "retangulo", "recorte", "texto"):
        edit.choose(tool)
        draw(edit, 100, 100, 100, 100)
    assert not edit.items and len(edit.notices) == 4


def test_undo_and_redo_include_the_crop(qtbot, edit):
    original = edit.image
    edit.choose("recorte")
    draw(edit, 100.4, 50.4, 499.6, 249.6)
    cropped = edit.image
    assert same(cropped, coded(800, 400).crop((100, 50, 500, 250)))
    edit.choose("tarja")
    edit.add(logic.Redaction(logic.Rect(0, 0, 10, 10)))  # conta a partir do recorte
    covered = edit.image
    assert covered.getpixel((9, 9)) == (0, 0, 0) and covered.getpixel((10, 10)) == (110, 60, 7)
    edit.canvas.setFocus()
    qtbot.keyClick(edit.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert same(edit.image, cropped)
    edit.undo_button.click()
    assert same(edit.image, original) and not edit.undo_button.isEnabled()
    qtbot.keyClick(edit.canvas, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    edit.redo_button.click()
    assert same(edit.image, covered) and not edit.redo_button.isEnabled()
    edit.undo()
    edit.add(logic.Redaction(logic.Rect(5, 5, 5, 5)))
    assert not edit.redo_button.isEnabled()


def test_canvas_shows_the_rendered_image(edit):
    edit.load(Image.new("RGB", (800, 400), "white"))
    edit.add(logic.Redaction(logic.Rect(200, 100, 200, 100)))
    seen, ratio = edit.canvas.grab().toImage(), edit.canvas.devicePixelRatioF()
    factor = edit.canvas.factor * ratio
    assert seen.pixelColor(round(300 * factor), round(150 * factor)).lightness() == 0
    assert seen.pixelColor(round(500 * factor), round(150 * factor)).lightness() == 255
    edit.clear()
    assert edit.image is None and edit.canvas.height() == 0


# -- tela -------------------------------------------------------------------
@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


def finish(loop, page) -> None:
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


class FakeClipboard:
    image = None

    def setImage(self, image) -> None:  # noqa: N802
        self.image = image


@pytest.fixture
def page(qtbot, tool_context, monkeypatch, loop):
    """A tela dentro de uma janela maximizada, que anota se estava visível em cada captura."""
    monkeypatch.setattr(ui, "HIDE_MS", 10)
    window = QWidget()
    qtbot.addWidget(window)
    context = tool_context("captura_tela")
    page = context.app.registry.page_class("captura_tela")(context)
    page.clipboard = FakeClipboard()
    QVBoxLayout(window).addWidget(page)
    window.showMaximized()
    page.visible_when_grabbed = []
    grab = screens.grab_pixels

    def spy(screen):
        page.visible_when_grabbed.append(window.isVisible())
        return grab(screen)

    monkeypatch.setattr(screens, "grab_pixels", spy)
    yield page
    page.shutdown()


def returned(page) -> bool:
    window = page.window()
    return window.isVisible() and window.isMaximized() and page.region_button.isEnabled()


def test_capture_of_all_screens_without_the_window(qtbot, page):
    page.start("all")
    assert not page.window().isVisible() and not page.region_button.isEnabled()
    page.start("all")  # uma captura por vez
    qtbot.waitUntil(lambda: page.editor.image is not None)
    assert page.visible_when_grabbed == [False, False] and returned(page)
    assert page.editor.image.size == (540, 210) and page.result.isVisible()


def test_capture_of_the_chosen_monitor(qtbot, page, monitors, monkeypatch):
    page.monitors.setCurrentIndex(2)
    page.start("monitor")
    qtbot.waitUntil(lambda: page.editor.image is not None)
    assert same(page.editor.image, monitors[1].image)
    page.editor.clear()
    page.monitors.setCurrentIndex(0)
    monkeypatch.setattr(page, "screen", lambda: monitors[0])
    page.start("monitor")
    qtbot.waitUntil(lambda: page.editor.image is not None)
    assert same(page.editor.image, monitors[0].image)


def test_monitor_list_only_with_more_than_one(page, monitors):
    assert page.monitors.isVisible() and page.all_button.isVisible()
    del monitors[1]
    page.refresh_monitors()
    assert not page.monitors.isVisible() and not page.all_button.isVisible()


def test_region_goes_to_the_editor(qtbot, page, monitors):
    page.start("region")
    qtbot.waitUntil(lambda: page.selector is not None)
    windows = list(page.selector.windows)
    assert not page.window().isVisible()
    drag(windows[1], 20, 20, 60, 40)
    qtbot.keyClick(windows[1], Qt.Key.Key_Return)
    assert same(page.editor.image, monitors[1].image.crop((30, 30, 90, 60)))
    assert returned(page) and not any(window.isVisible() for window in windows)


def test_cancelled_region_brings_the_window_back(qtbot, page):
    page.start("region")
    qtbot.waitUntil(lambda: page.selector is not None)
    qtbot.keyClick(page.selector.windows[0], Qt.Key.Key_Escape)
    assert returned(page) and page.editor.image is None
    assert "cancelada" in page.status.text()


@pytest.mark.parametrize("where", ["grab_pixels", "to_pillow"])
def test_error_brings_the_window_back(qtbot, page, monkeypatch, caplog, where):
    def fail(*_):
        raise RuntimeError("dado sigiloso")

    monkeypatch.setattr(screens, where, fail)
    page.start("region")
    qtbot.waitUntil(lambda: returned(page))
    assert page.status.text() == "Não foi possível capturar a tela."
    assert "sigiloso" not in caplog.text and "RuntimeError" in caplog.text


def test_error_when_opening_the_selection_brings_the_window_back(qtbot, page, monkeypatch):
    monkeypatch.setattr(overlay.Selector, "show", lambda self: 1 / 0)
    page.start("region")
    qtbot.waitUntil(lambda: returned(page))
    assert page.selector is None


@pytest.mark.parametrize("during", ["espera", "seleção"])
def test_shutdown_brings_the_window_back(qtbot, page, during):
    if during == "espera":
        page.wait.setCurrentIndex(3)
    page.start("region")
    if during == "seleção":
        qtbot.waitUntil(lambda: page.selector is not None)
    page.shutdown()
    assert returned(page) and page.selector is None and not page._timer.isActive()


def test_wait_is_added_to_the_time_to_hide(page):
    page.wait.setCurrentIndex(1)
    page.start("all")
    assert page._timer.interval() == 3010


def test_window_reopened_during_the_wait_is_hidden_again(qtbot, page):
    page.start("all")
    page.window().show()
    qtbot.waitUntil(lambda: page.editor.image is not None)
    assert page.visible_when_grabbed == [False, False] and returned(page)


def test_black_capture_shows_the_reason(qtbot, page, monitors):
    monitors[:] = [FakeScreen("A", 0, 0, Image.new("RGB", (90, 60)), 1.0)]
    page.start("all")
    qtbot.waitUntil(lambda: page.editor.image is not None)
    assert "vídeo protegido" in page.status.text()


def test_open_image_and_a_broken_file(loop, page, tmp_path, monkeypatch):
    path = tmp_path / "foto.png"
    coded(40, 30).save(path)
    monkeypatch.setattr(dialogs, "ask_open_paths", lambda *a, **k: [path])
    page.open_image()
    finish(loop, page)
    assert same(page.editor.image, coded(40, 30)) and "perfil de cor" in page.status.text()
    path.write_bytes(b"x")
    page.open_image()
    finish(loop, page)
    assert "Não foi possível abrir" in page.status.text() and page.editor.image.size == (40, 30)


def test_new_capture_asks_before_losing_annotations(qtbot, page, monkeypatch):
    page._edit(coded(50, 50))
    page.editor.add(logic.Redaction(logic.Rect(0, 0, 9, 9)))
    answers = [False, True]
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: answers.pop(0))
    page.start("all")
    assert page.window().isVisible() and page.editor.items
    page.start("all")
    qtbot.waitUntil(lambda: not page.editor.items)
    assert not answers


SECRET = (200, 30, 40)


def temporary_files(page) -> list:
    """O que a ferramenta deixou na Lixeira ou na pasta de dados do app."""
    app = page.ctx.app
    assert app.trash.count_pending() == 0
    folders = (app.paths.staging, app.paths.temp)
    return [path for folder in folders for path in folder.rglob("*") if path.is_file()]


@pytest.fixture
def folder(tmp_path):
    """Pasta do usuário, separada dos dados do app."""
    folder = tmp_path / "saida"
    folder.mkdir()
    return folder


def with_secret(page) -> logic.Rect:
    """Um print com um dado, já coberto pela tarja."""
    image, area = Image.new("RGB", (80, 60), "white"), logic.Rect(10, 10, 30, 20)
    image.paste(SECRET, (12, 12, 35, 25))
    page._edit(image)
    page.editor.add(logic.Redaction(area))
    return area


def colors(image: Image.Image) -> set:
    return {color for _, color in image.convert("RGB").getcolors(1 << 24)}


def test_copy_delivers_the_flattened_image(page):
    with_secret(page)
    page.copy()
    assert colors(screens.to_pillow(page.clipboard.image)) == {(0, 0, 0), (255, 255, 255)}
    assert "Win+V" in page.status.text()


@pytest.mark.parametrize("name", ["a.png", "a.jpg", "a.JPEG", "sem extensao"])
def test_saved_file_has_no_pixel_under_the_redaction(loop, page, folder, monkeypatch, name):
    with_secret(page)
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(folder / name))
    page.save()
    finish(loop, page)
    (saved,) = folder.iterdir()
    assert saved.name == (name if "." in name else "sem extensao.png")
    with Image.open(saved) as image:
        assert image.format == ("PNG" if saved.suffix == ".png" else "JPEG")
        assert SECRET not in colors(image)
        assert image.convert("RGB").getpixel((20, 18)) == (0, 0, 0)
        assert not image.getexif()
    assert not temporary_files(page)
    assert page._may_replace()  # salvo: não há o que perder


def test_existing_files_are_only_replaced_after_the_dialog(loop, page, folder, monkeypatch):
    with_secret(page)
    chosen = folder / "a"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(chosen))
    (folder / "a.png").write_bytes(b"antigo")
    page.save()  # o diálogo perguntou por "a", não por "a.png"
    finish(loop, page)
    assert (folder / "a.png").read_bytes() == b"antigo" and "Já existe" in page.status.text()
    chosen = folder / "a.png"
    page.save()
    finish(loop, page)
    assert chosen.read_bytes().startswith(b"\x89PNG")


def test_opened_file_is_never_overwritten(loop, page, tmp_path, monkeypatch):
    path = tmp_path / "foto.png"
    coded(40, 30).save(path)
    before = path.read_bytes()
    page.open_path(path)
    finish(loop, page)
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(path))
    page.save()
    assert path.read_bytes() == before and "nunca é sobrescrito" in page.status.text()


def test_missed_redaction_asks_before_leaving(page, monkeypatch):
    page._edit(coded(300, 200))
    page.editor.choose("tarja")
    draw(page.editor, 400, 20, 450, 60)
    assert "não cobriu nada" in page.status.text()
    asked = []
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: asked.append(a[1]))
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: pytest.fail("salvaria"))
    page.copy()
    page.save()
    assert len(asked) == 2 and page.clipboard.image is None


def test_failed_and_cancelled_save_keep_the_annotations(loop, page, folder, monkeypatch):
    with_secret(page)
    answers = ["", str(folder / "nao-existe" / "a.png")]
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: answers.pop(0))
    page.save()
    assert page.task is None
    page.save()
    finish(loop, page)
    assert "Não foi possível salvar" in page.status.text() and page.save_button.isEnabled()
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)
    assert not page._may_replace() and not list(folder.iterdir())
