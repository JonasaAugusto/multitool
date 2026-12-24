"""Entrega de arquivo entre duas ferramentas inventadas, dentro do app."""

from __future__ import annotations

import sys
import uuid

import pytest
from loguru import logger

from featherbox import export
from featherbox.core.manifest import ManifestError, load_manifest
from featherbox.core.registry import ToolRegistry
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui.main_window import MainWindow
from featherbox_kit.handoff import FileOffer, HandoffError


def write_manifest(folder, extra=""):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tool.toml").write_text(
        f'id = "{folder.name}"\nname = "Nome de {folder.name}"\ndescription = "Teste."\n'
        f'category = "Dev"\nentry = "ui:Page"\n{extra}\n',
        "utf-8",
    )
    return folder


# --- Manifesto -----------------------------------------------------------------------------------


def test_manifest_says_what_the_tool_accepts(tmp_path):
    folder = write_manifest(tmp_path / "demo", 'accepts = ["audio"]')
    assert load_manifest(folder).accepts == ("audio",)
    write_manifest(folder)
    assert load_manifest(folder).accepts == ()


@pytest.mark.parametrize("value", ['"audio"', '["video"]', '["audio", 1]', "[[]]", "true", "{}"])
def test_invalid_accepts_is_refused(tmp_path, value):
    folder = write_manifest(tmp_path / "demo", f"accepts = {value}")
    with pytest.raises(ManifestError, match="accepts"):
        load_manifest(folder)


def test_current_manifests_remain_valid():
    registry = ToolRegistry()
    assert registry.manifests and not registry.errors


def test_tool_with_accepts_can_be_exported(fake_repo, tmp_path):
    manifest = fake_repo.tool / "tool.toml"
    manifest.write_text(manifest.read_text("utf-8") + 'accepts = ["audio"]\n', "utf-8")
    export.export_tool("demo", tmp_path / "saida", fake_repo.root)
    assert (tmp_path / "saida" / "demo" / "logic.py").is_file()


# --- Contexto ------------------------------------------------------------------------------------

PAGE = """\
from PySide6.QtWidgets import QWidget


class Page(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.offers = []
        self.work = "em andamento"

    def receive_file(self, offer):
        self.offers.append(offer)
"""
SECRET = "reuniao-sigilosa"


@pytest.fixture
def make_app(tmp_path, monkeypatch, make_services):
    """Serviços do app com ferramentas inventadas: make_app(origem=..., destino=...)."""
    package = f"ferramentas_{uuid.uuid4().hex}"
    root = tmp_path / package
    monkeypatch.syspath_prepend(tmp_path)

    def factory(**tools):
        for tool_id, (extra, page) in tools.items():
            folder = write_manifest(root / tool_id, extra)
            (folder / "ui.py").write_text(page, "utf-8")
        services = make_services()
        services.registry = ToolRegistry(root, package)
        services.settings.update(login_enabled=False)
        return services

    yield factory
    for name in [n for n in sys.modules if n.startswith(package)]:
        del sys.modules[name]


@pytest.fixture
def sound(tmp_path):
    path = tmp_path / f"{SECRET}.m4a"
    path.write_bytes(b"som")
    return path


def accepts(order=100):
    return f'accepts = ["audio"]\norder = {order}'


def imported(services):
    return [n for n in sys.modules if n.startswith(services.registry.package + ".")]


def test_without_a_window_nobody_receives(make_app, sound):
    services = make_app(origem=("", PAGE), destino=(accepts(), PAGE))
    ctx = services.page_context("origem")
    assert not ctx.can_send("audio")
    with pytest.raises(HandoffError):
        ctx.send_file("audio", sound, "som.m4a")


def test_receiver_is_the_first_in_order_except_the_origin(make_app, sound):
    services = make_app(
        origem=(accepts(1), PAGE), depois=(accepts(30), PAGE), antes=(accepts(20), PAGE)
    )
    delivered = []
    remove = services.set_file_delivery(lambda tool, offer: delivered.append((tool, offer)))
    ctx = services.page_context("origem")
    assert ctx.can_send("audio") and not ctx.can_send("video")
    ctx.send_file("audio", sound, "som.m4a")
    assert delivered == [("antes", FileOffer("audio", sound, "som.m4a"))]
    assert not imported(services)
    remove()
    assert not ctx.can_send("audio")


def test_only_the_origin_accepting_means_no_receiver(make_app, sound):
    services = make_app(origem=(accepts(), PAGE), outra=("", PAGE))
    services.set_file_delivery(lambda *args: pytest.fail("não havia destino"))
    ctx = services.page_context("origem")
    assert not ctx.can_send("audio")
    with pytest.raises(HandoffError):
        ctx.send_file("audio", sound, "som.m4a")


def test_removing_an_old_delivery_keeps_the_current_one(make_app):
    services = make_app(origem=("", PAGE), destino=(accepts(), PAGE))
    old = services.set_file_delivery(lambda *args: None)
    services.set_file_delivery(lambda *args: None)
    old()
    assert services.page_context("origem").can_send("audio")


def test_missing_or_invalid_file_never_reaches_the_receiver(make_app, sound, tmp_path):
    services = make_app(origem=("", PAGE), destino=(accepts(), PAGE))
    services.set_file_delivery(lambda *args: pytest.fail("não devia entregar"))
    ctx = services.page_context("origem")
    empty = tmp_path / "vazio.m4a"
    empty.touch()
    sound.unlink()
    for path in (sound, empty, tmp_path):
        with pytest.raises(HandoffError):
            ctx.send_file("audio", path, "som.m4a")


def test_released_origin_sends_nothing(make_app, sound):
    services = make_app(origem=("", PAGE), destino=(accepts(), PAGE))
    services.set_file_delivery(lambda *args: pytest.fail("a origem foi fechada"))
    ctx = services.page_context("origem")
    ctx.release()
    assert not ctx.can_send("audio")
    ctx.send_file("audio", sound, "som.m4a")


# --- Janela --------------------------------------------------------------------------------------

REFUSES = PAGE.replace(
    "        self.offers.append(offer)\n",
    '        raise HandoffError("Termine o trabalho atual primeiro.")\n',
).replace("from PySide6", "from featherbox_kit.handoff import HandoffError\nfrom PySide6")
BREAKS = PAGE.replace(
    "        self.offers.append(offer)\n",
    '        raise RuntimeError(f"falhou com {offer.path} {offer.name}")\n',
)
NO_METHOD = PAGE.replace("def receive_file", "def other")
FAILS_TO_OPEN = PAGE.replace("        self.ctx = ctx\n", '        raise RuntimeError("interno")\n')
FAILS_TO_SHOW = PAGE + '\n    def on_show(self):\n        raise RuntimeError("interno")\n'


@pytest.fixture
def make_window(qtbot, make_app):
    created = []

    def factory(page, origin=PAGE):
        services = make_app(origem=("", origin), destino=(accepts(), page))
        window = MainWindow(services, AutoBackup(BackupManager(services)))
        window.allow_close = True
        qtbot.addWidget(window)
        created.append(window)
        return window

    yield factory
    for window in created:
        window.shutdown()


@pytest.fixture
def log():
    lines = []
    # Mesmas opções de core/log.py; só o nível é mais detalhado.
    options = {"level": "TRACE", "backtrace": False, "diagnose": False}
    sink = logger.add(lambda line: lines.append(str(line)), **options)
    yield lines
    logger.remove(sink)


def shown(window):
    """Chave da tela à vista."""
    current = window.stack.currentWidget()
    return next((key for key, area in window.pages.items() if area is current), None)


def test_receiver_opens_with_the_file_and_starts_nothing(make_window, sound, tmp_path, log):
    window = make_window(PAGE)
    origin = window.open_tool("origem")
    assert origin.ctx.can_send("audio")
    assert not [name for name in imported(window.app) if ".destino" in name]

    before = sorted(tmp_path.rglob("*.m4a"))
    origin.ctx.send_file("audio", sound, f"{SECRET}.m4a")

    assert shown(window) == "tool:destino"
    page = window.pages["tool:destino"].widget()
    assert page.offers == [FileOffer("audio", sound, f"{SECRET}.m4a")]
    assert not window.app.running_tasks() and not window.app.trash.count_pending()
    assert sorted(tmp_path.rglob("*.m4a")) == before and sound.read_bytes() == b"som"
    assert not [p for p in window.app.paths.temp.rglob("*") if p.is_file()]
    assert SECRET not in "".join(log)


def test_open_receiver_keeps_its_page(make_window, sound):
    window = make_window(PAGE)
    page = window.open_tool("destino")
    page.work = "texto que o usuário digitou"
    window.open_tool("origem").ctx.send_file("audio", sound, "som.m4a")
    assert window.pages["tool:destino"].widget() is page
    assert page.work == "texto que o usuário digitou" and len(page.offers) == 1


def test_refusal_returns_to_the_origin_and_keeps_the_work(make_window, sound):
    window = make_window(REFUSES)
    busy = window.open_tool("destino")
    origin = window.open_tool("origem")
    with pytest.raises(HandoffError, match="Termine o trabalho atual primeiro"):
        origin.ctx.send_file("audio", sound, "som.m4a")
    assert shown(window) == "tool:origem"
    assert window.pages["tool:origem"].widget() is origin
    assert window.pages["tool:destino"].widget() is busy and busy.work == "em andamento"


@pytest.mark.parametrize("page", [BREAKS, NO_METHOD, FAILS_TO_OPEN, FAILS_TO_SHOW])
def test_broken_receiver_does_not_disturb_the_origin(make_window, sound, log, page):
    window = make_window(page)
    origin = window.open_tool("origem")
    for _ in range(2):
        with pytest.raises(HandoffError) as caught:
            origin.ctx.send_file("audio", sound, f"{SECRET}.m4a")
        assert "Nome de destino" in str(caught.value)
        assert "interno" not in str(caught.value) and SECRET not in str(caught.value)
        assert shown(window) == "tool:origem"
        assert window.stack.count() == len(window.pages)  # nenhuma página de erro sobrou
    assert SECRET not in "".join(log)


def test_missing_file_does_not_open_the_receiver(make_window, sound):
    window = make_window(PAGE)
    origin = window.open_tool("origem")
    sound.unlink()
    with pytest.raises(HandoffError):
        origin.ctx.send_file("audio", sound, "som.m4a")
    assert shown(window) == "tool:origem" and "tool:destino" not in window.pages


def test_origin_closed_by_a_restore_sends_nothing(make_window, sound):
    window = make_window(PAGE)
    ctx = window.open_tool("origem").ctx
    window.open_home()
    window.reload_pages()
    ctx.send_file("audio", sound, "som.m4a")
    assert "tool:destino" not in window.pages


def test_closed_window_receives_nothing(make_window):
    window = make_window(PAGE)
    ctx = window.open_tool("origem").ctx
    window.shutdown()
    assert not ctx.can_send("audio")
