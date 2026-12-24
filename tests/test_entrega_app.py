"""Entrega de arquivo entre duas ferramentas inventadas, dentro do app."""

from __future__ import annotations

import sys
import uuid

import pytest

from featherbox import export
from featherbox.core.manifest import ManifestError, load_manifest
from featherbox.core.registry import ToolRegistry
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
