"""Kit com Qt: tela de ferramenta aberta fora do Featherbox."""

from __future__ import annotations

import asyncio
import importlib
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from featherbox_kit.ai import MissingKeyError
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs, host, widgets
from featherbox_kit.qt.host import LocalFiles, StandaloneContext, run_page

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def context(tmp_path):
    result = StandaloneContext("exemplo", models_dir=tmp_path / "modelos")
    yield result
    result.close()


@pytest.fixture
def files():
    result = LocalFiles()
    yield result
    result.close()


@pytest.mark.parametrize(
    ("old", "new"),
    [("api", "widgets"), ("dialogs", "dialogs"), ("icons", "icons"), ("theme", "theme")],
)
def test_old_names_are_the_same_module(old, new):
    kit = importlib.import_module(f"featherbox_kit.qt.{new}")
    assert importlib.import_module(f"featherbox.ui.{old}") is kit
    assert getattr(importlib.import_module("featherbox.ui"), old) is kit


def test_page_saves_with_save_button(qtbot, context, tmp_path, monkeypatch):
    page = widgets.ToolPage(context)
    qtbot.addWidget(page)
    save = widgets.SaveButton(context)
    page.body.addWidget(save)
    save.set_artifact(context.files.create("saida.txt", b"conteudo"))
    target = tmp_path / "destino" / "saida.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    with qtbot.waitSignal(save.saved):
        save.click()
    assert target.read_bytes() == b"conteudo"


def test_save_button_reports_discarded_file(qtbot, context, monkeypatch):
    save = widgets.SaveButton(context)
    qtbot.addWidget(save)
    item = context.files.create("a.txt", b"x")
    save.set_artifact(item)
    context.files.discard(item.id)
    errors = []
    monkeypatch.setattr(dialogs, "error", lambda *a: errors.append(a[-1]))
    save.click()
    assert errors and not save.isEnabled()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("../../fora.txt", "fora.txt"),
        ("..\\..\\fora.txt", "fora.txt"),
        ("C:\\Windows\\win.ini", "win.ini"),
        ("a:oculto.txt", "a_oculto.txt"),
        ("..", "arquivo"),
        ("", "arquivo"),
        ("CON.txt", "_CON.txt"),
        ("NUL.tar.gz", "_NUL.tar.gz"),
    ],
)
def test_local_files_keep_only_base_name(files, given, expected):
    item = files.create(given, b"x")
    assert item.name == item.path.name == expected
    assert item.path.resolve().is_relative_to(files.folder.resolve())
    assert item.path.read_bytes() == b"x"


def test_local_files_limit_name_length(files):
    item = files.create("a" * 400 + ".txt", b"x")
    assert len(item.name) <= 150 and item.name.endswith(".txt")


def test_local_files_do_not_mix_equal_names(files):
    first, second = files.create("a.txt", b"1"), files.create("a.txt", b"2")
    assert files.get(first.id).path.read_bytes() == b"1"
    assert files.get(second.id).path.read_bytes() == b"2"


def test_local_files_close_removes_everything():
    files = LocalFiles()
    files.create("a.txt", b"x")
    folder = files.folder
    assert folder.is_dir()
    files.close()
    files.close()
    assert not folder.exists()
    with pytest.raises(FileError):
        files.create("b.txt", b"x")


def test_unknown_id_is_a_file_error(files, tmp_path):
    with pytest.raises(FileError):
        files.get("nada")
    with pytest.raises(FileError):
        files.save_to("nada", tmp_path / "a.txt")
    files.discard("nada")


def test_saved_file_survives_discard_and_close(tmp_path):
    files = LocalFiles()
    item = files.create("a.txt", b"x")
    target = files.save_to(item.id, tmp_path / "a.txt")
    assert not item.path.exists()
    saved = files.get(item.id)
    assert saved.path == target and not saved.is_pending
    # Salvar de novo copia a partir do destino anterior, como no app.
    assert files.save_to(item.id, tmp_path / "b.txt").read_bytes() == b"x"
    files.discard(item.id)
    files.close()
    assert target.read_bytes() == b"x"


def test_saving_inside_temporary_folder_is_refused(files):
    item = files.create("a.txt", b"x")
    with pytest.raises(FileError):
        files.save_to(item.id, files.folder / "b.txt")
    assert files.get(item.id).is_pending


def test_temp_dir_is_removed_even_after_error(files):
    with files.temp_dir() as folder:
        (folder / "sub").mkdir()
        (folder / "sub" / "parte.bin").write_bytes(b"x")
        assert folder.is_relative_to(files.folder)
    assert not folder.exists()
    with pytest.raises(RuntimeError), files.temp_dir() as folder:
        raise RuntimeError("falhou")
    assert not folder.exists()


def test_adopt_moves_the_file(files, tmp_path):
    with files.temp_dir() as folder:
        source = folder / "bruto.tmp"
        source.write_bytes(b"video")
        item = files.adopt(source, "../Vídeo: final.mp4")
        assert not source.exists()
    assert item.name == "Vídeo_ final.mp4"
    assert item.is_pending and files.get(item.id).path.read_bytes() == b"video"
    other = tmp_path / "nome.txt"
    other.write_bytes(b"x")
    assert files.adopt(other).name == "nome.txt"


def test_writing_registers_only_existing_files(files):
    with files.writing("a.txt") as path:
        path.write_bytes(b"x")
    assert files.get(path.parent.name).path == path
    with pytest.raises(FileError), files.writing("b.txt") as missing:
        pass
    with pytest.raises(RuntimeError), files.writing("c.txt") as broken:
        broken.write_bytes(b"pela metade")
        raise RuntimeError("falhou")
    for path in (missing, broken):
        assert not path.parent.exists()
        with pytest.raises(FileError):
            files.get(path.parent.name)


def test_ai_must_be_provided(context):
    with pytest.raises(MissingKeyError, match="StandaloneContext"):
        _ = context.ai


def test_provided_ai_is_used():
    client = object()
    context = StandaloneContext("exemplo", ai=client, ai_model="modelo-x")
    assert context.ai is client
    assert context.ai_model == "modelo-x"
    context.close()


def test_data_stays_in_memory_unless_a_store_is_given(context, tmp_path):
    assert type(context.data) is MemoryData
    store = JsonData(tmp_path / "dados.json")
    other = StandaloneContext("exemplo", data=store)
    assert other.data is store
    other.close()


def test_settings_may_be_missing(context):
    assert getattr(context.settings, "intervalo", 10) == 10
    other = StandaloneContext("exemplo", settings={"intervalo": 5})
    assert other.settings.intervalo == 5
    other.close()


def test_app_only_members_do_nothing(context):
    assert context.service() is None
    assert context.confirm_change() is None


def test_unsaved_note_says_what_happens_in_each_place(context, tool_context):
    assert context.unsaved_note == "Se não salvar, o arquivo é apagado ao fechar a janela."
    app = tool_context("qr_code").unsaved_note
    assert app == "Se não salvar, o arquivo fica na Lixeira até expirar."


def test_models_folder_is_created_on_access(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "_local_data_dir", lambda: tmp_path)
    context = StandaloneContext("exemplo")
    assert not list(tmp_path.iterdir())
    assert context.models_dir == tmp_path / "exemplo" / "modelos"
    assert context.models_dir.is_dir()


@pytest.mark.parametrize("tool_id", ["", "../fora", "a/b", "C:"])
def test_tool_id_cannot_leave_data_folder(tool_id):
    with pytest.raises(ValueError):
        StandaloneContext(tool_id)


def test_signal_keeps_last_state(context):
    context.set_signal("busy", "Trabalhando")
    assert context.signal == ("busy", "Trabalhando")
    with pytest.raises(ValueError):
        context.set_signal("roxo", "x")
    context.clear_signal()
    assert context.signal is None


def test_run_async_delivers_result_error_and_ignores_cancel(context, caplog):
    done, errors = [], []

    async def ok():
        return 7

    async def fail():
        raise RuntimeError("falhou")

    async def main():
        context.run_async(ok(), done.append, errors.append)
        context.run_async(fail(), done.append, errors.append)
        context.run_async(fail())
        waiting = context.run_async(asyncio.sleep(60), done.append, errors.append)
        await asyncio.sleep(0.01)
        waiting.cancel()
        await asyncio.sleep(0.01)
        assert waiting.cancelled()

    asyncio.run(main())
    assert done == [7]
    assert [str(e) for e in errors] == ["falhou"]
    assert "segundo plano" in caplog.text


def test_close_cancels_running_tasks(context):
    async def main():
        task = context.run_async(asyncio.sleep(60))
        await asyncio.sleep(0)
        context.close()
        await asyncio.wait([task], timeout=1)
        assert task.cancelled()

    asyncio.run(main())


PAGE = """
import asyncio, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("featherbox", "qt_material"):
            raise ImportError(f"o kit não pode importar {name}")

sys.meta_path.insert(0, Block())
import importlib, pkgutil
import featherbox_kit.qt
names = [m.name for m in pkgutil.iter_modules(featherbox_kit.qt.__path__)]
for name in names:
    importlib.import_module(f"featherbox_kit.qt.{name}")
assert {"dialogs", "host", "icons", "theme", "widgets"} <= set(names), names
assert "qasync" not in sys.modules, "qasync carregado cedo demais"

from PySide6.QtCore import QTimer
from featherbox_kit.qt import dialogs, host, widgets

target = Path(sys.argv[2])
dialogs.ask_save_path = lambda *a, **k: str(target)
events = []

class Page(widgets.ToolPage):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.button = widgets.SaveButton(ctx)
        self.body.addWidget(self.button)
        QTimer.singleShot(0, self.start)

    def start(self):
        self.ctx.run_async(self.work(), self.ready)
        self.ctx.run_async(self.slow())

    async def work(self):
        await asyncio.sleep(0.01)
        return b"pronto"

    async def slow(self):
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.01)
            events.append("tarefa encerrada")

    def ready(self, data):
        self.button.set_artifact(self.ctx.files.create("a.txt", data))
        self.button.click()
        self.ctx.files.create("sobra.txt", b"x")
        self.folder = self.ctx.files.folder
        self.ctx.notify("Pronto", "arquivo salvo")
        texts = [w.text() for w in self.window().findChildren(widgets.StatusLabel)]
        assert "Pronto: arquivo salvo" in texts, texts
        events.append(self.window().windowTitle())
        self.window().close()

    def shutdown(self):
        events.append("shutdown")
        assert self.folder.is_dir()
        Page.last_folder = self.folder

context = host.StandaloneContext("exemplo")
assert host.run_page(Page, context, title="Exemplo") == 0
assert events == ["Exemplo", "shutdown", "tarefa encerrada"], events
assert not Page.last_folder.exists()
assert target.read_bytes() == b"pronto"
assert not [m for m in sys.modules if m.split(".")[0] == "featherbox"]
"""


SERVICE_PAGE = (
    PAGE.split("from PySide6.QtCore import QTimer")[0]
    + """
from PySide6.QtCore import QTimer
from featherbox_kit.data import JsonData
from featherbox_kit.events import Event
from featherbox_kit.qt import host, widgets
from featherbox_kit.service import ToolService

path = Path(sys.argv[2])
log = []

class Clock(ToolService):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.changed = Event()
        self.timer = None

    def is_active(self):
        return self.timer is not None

    def set_active(self, active):
        delay = getattr(self.ctx.settings, "delay", 60)
        self.timer = asyncio.get_event_loop().call_later(delay, self.tick)

    def tick(self):
        self.timer = None
        self.ctx.data.add("batidas", {"texto": "olá"})
        self.ctx.confirm_change()
        self.changed.emit()

    def shutdown(self):
        log.append("serviço encerrado")

class Page(widgets.ToolPage):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.service = ctx.service() or Clock(ctx)
        self.service.changed.subscribe(self.ticked)
        QTimer.singleShot(0, lambda: self.service.set_active(True))

    def ticked(self):
        log.append([value for _, value in self.ctx.data.items("batidas")])
        self.window().close()

    def shutdown(self):
        self.service.shutdown()

assert not path.exists()
for count in (1, 2):
    context = host.StandaloneContext("exemplo", data=JsonData(path), settings={"delay": 0.01})
    assert host.run_page(Page, context) == 0
    assert log == [[{"texto": "olá"}] * count, "serviço encerrado"], log
    log.clear()
assert not [m for m in sys.modules if m.split(".")[0] == "featherbox"]
"""
)


def _run_isolated(code: str, folder: Path, target: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(ROOT), str(target)],
        cwd=folder,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stderr.strip()


def test_page_runs_without_featherbox(tmp_path):
    _run_isolated(PAGE, tmp_path, tmp_path / "saida.txt")


def test_page_with_service_and_data_runs_without_featherbox(tmp_path):
    _run_isolated(SERVICE_PAGE, tmp_path, tmp_path / "dados.json")


HOST_STYLE = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QTableWidget

from featherbox_kit.qt import host, widgets

class Page(widgets.ToolPage):
    def __init__(self, ctx):
        super().__init__(ctx)
        for widget in own:
            widget.deleteLater()  # destruídos pelo laço da tela
        QTimer.singleShot(0, app.quit)

app = QApplication([])
style = "QWidget { color: red; }"
app.setStyleSheet(style)
own = [kind() for kind in (QComboBox, QTableWidget) for _ in range(20)]
assert host.run_page(Page, host.StandaloneContext("exemplo")) == 0
restored = app.styleSheet()
app.setStyleSheet(style)  # derrubava o processo
assert restored == style
Path(sys.argv[2]).touch()
"""


def test_run_page_gives_back_the_style_of_the_application(tmp_path):
    target = tmp_path / "terminou"
    _run_isolated(HOST_STYLE, tmp_path, target)
    assert target.exists()


def test_run_page_reuses_application_and_cleans_after_error(qapp, context):
    class Broken(widgets.ToolPage):
        def __init__(self, ctx):
            super().__init__(ctx)
            ctx.files.create("a.txt", b"x")
            raise RuntimeError("tela quebrada")

    style, quits = qapp.styleSheet(), qapp.quitOnLastWindowClosed()
    with pytest.raises(RuntimeError, match="tela quebrada"):
        run_page(Broken, context)
    assert QApplication.instance() is qapp
    assert qapp.quitOnLastWindowClosed() == quits
    assert qapp.styleSheet() == style
    with pytest.raises(FileError):
        context.files.create("b.txt", b"x")


def test_run_page_ends_when_application_quits(qapp, context):
    class Page(widgets.ToolPage):
        closed = False

        def __init__(self, ctx):
            super().__init__(ctx)
            QTimer.singleShot(0, qapp.quit)

        def shutdown(self):
            Page.closed = True

    style = qapp.styleSheet()
    assert run_page(Page, context) == 0
    assert Page.closed
    assert qapp.styleSheet() == style


@pytest.fixture
def unsaved(qtbot, monkeypatch, tmp_path):
    """Responde à oferta de salvar pelo texto do botão e à escolha do arquivo pelo caminho."""

    class Unsaved:
        presses, paths, asked = [], [], 0

        def ask(self, **options):
            return dialogs.offer_to_save(None, "Salvar?", "Pago.", "ata.txt", "olá", **options)

    state = Unsaved()

    def press(box):
        state.asked += 1
        wanted = state.presses.pop(0)
        if wanted == "Esc":
            return box.escapeButton().click()
        next(item for item in box.buttons() if item.text() == wanted).click()

    monkeypatch.setattr(QMessageBox, "exec", press)
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a: str(state.paths.pop(0)))
    return state


def test_offer_to_save_when_closing(unsaved, tmp_path, monkeypatch):
    unsaved.presses, unsaved.paths = ["Salvar", "Salvar"], ["", tmp_path / "ata.txt"]
    assert unsaved.ask() == dialogs.SAVED and unsaved.asked == 2  # desistir do nome não perde nada
    assert (tmp_path / "ata.txt").read_text("utf-8") == "olá"
    for answer in ("Descartar", "Esc"):
        unsaved.presses = [answer]
        assert unsaved.ask() == dialogs.DROPPED
    monkeypatch.setattr(QGuiApplication, "isSavingSession", lambda *a: True, raising=False)
    assert unsaved.ask() == dialogs.DROPPED and unsaved.asked == 4  # o Windows não pode esperar


def test_offer_to_save_that_can_be_cancelled(unsaved, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(dialogs, "error", lambda *a: errors.append(a[-1]))
    for answer, path in (("Esc", ""), ("Cancelar", ""), ("Salvar", ""), ("Salvar", tmp_path)):
        unsaved.presses, unsaved.paths = [answer], [path]
        assert unsaved.ask(can_cancel=True) == dialogs.CANCELLED
    assert len(errors) == 1 and not list(tmp_path.iterdir())
    unsaved.presses = ["Descartar"]
    assert unsaved.ask(can_cancel=True) == dialogs.DROPPED


@pytest.mark.parametrize("show", [dialogs.info, dialogs.error, dialogs.confirm])
def test_messages_show_the_text_as_it_is(qtbot, monkeypatch, show):
    marked, seen = "Ana <b>negrito</b> & fim", []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: seen.append(box))
    for name in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, name, lambda *a: pytest.fail("adivinharia o formato"))
    show(None, "Título", marked)
    assert seen[0].text() == marked and seen[0].textFormat() == Qt.TextFormat.PlainText
