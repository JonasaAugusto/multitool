"""Tela dentro do app, com arquivos gerados na hora, e comparação das cópias com outros leitores."""

import asyncio
import hashlib
import io
import logging
import threading

import docx
import pytest
from PIL import Image, ImageOps
from pypdf import PdfWriter
from PySide6.QtWidgets import QLabel

from .. import logic, ui
from ..report import Cancelled, Finding, Report
from .test_cli import signed


@pytest.fixture
def page(qtbot, tool_context):
    page = ui.CleanerPage(tool_context("limpa_metadados"))
    qtbot.addWidget(page)
    return page


@pytest.fixture
def folder(tmp_path, monkeypatch):
    folder = tmp_path / "limpos"
    folder.mkdir()
    monkeypatch.setattr(ui.dialogs, "ask_directory", lambda *_: str(folder))
    return folder


def picture(path, **options):
    """Metade vermelha e metade azul, para uma posição errada aparecer."""
    image = Image.new("RGB", (60, 40), "red")
    image.paste("blue", (30, 0, 60, 40))
    exif = Image.Exif()
    exif[0x013B], exif[0x0112] = "AUTORA-FICTICIA", 6
    image.save(path, exif=exif, **options)
    return path


def document(path):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.add_metadata({"/Author": "AUTORA-FICTICIA"})
    writer.write(path)
    return path


def run(page, during=None):
    async def scenario():
        page.start()
        for _ in range(1000):
            if during:
                during()
            if page.stop is None:
                return
            await asyncio.sleep(0.02)
        raise AssertionError("a limpeza não terminou")

    asyncio.run(scenario())


def shown(page):
    return "\n".join(label.text() for label in page.results.findChildren(QLabel))


def names(folder):
    return sorted(path.name for path in folder.iterdir())


def test_batch_saves_two_and_explains_the_bad_one(page, folder, tmp_path):
    bad = tmp_path / "ruim.png"
    bad.write_bytes(b"nada")
    sources = [picture(tmp_path / "foto.jpg"), bad, document(tmp_path / "doc.pdf")]
    before = [hashlib.sha256(path.read_bytes()).digest() for path in sources]
    page.add_files([*sources, sources[0]])
    assert len(page.paths()) == 3
    run(page)
    assert names(folder) == ["doc-sem-metadados.pdf", "foto-sem-metadados.jpg"]
    assert [hashlib.sha256(path.read_bytes()).digest() for path in sources] == before
    text = shown(page)
    assert "Removido:" in text and "AUTORA-FICTICIA" in text
    assert "• Orientação da foto" in text and "não contém um arquivo PNG" in text
    status = page.status.text()
    assert "2 cópia(s) salva(s)" in status and "1 arquivo(s) não foram salvos" in status
    assert "restou" in status and page.status.property("level") == "warn"
    assert page.run_button.isEnabled() and not page.cancel_button.isEnabled()

    run(page)  # de novo, na mesma pasta: nada é trocado
    assert len(names(folder)) == 4 and "foto-sem-metadados (2).jpg" in names(folder)


def test_cancel_in_the_middle_leaves_no_partial(page, folder, tmp_path, monkeypatch):
    page.add_files([picture(tmp_path / f"{n}.jpg") for n in range(3)])
    started, real = threading.Event(), logic.clean

    def slow(source, partial, *, cancel, **options):
        if source.name == "0.jpg":
            return real(source, partial, cancel=cancel, **options)
        partial.write_bytes(b"pela metade")
        started.set()
        assert cancel.wait(10)
        raise Cancelled

    monkeypatch.setattr(ui.logic, "clean", slow)
    run(page, during=lambda: started.is_set() and page.cancel())
    assert names(folder) == ["0-sem-metadados.jpg"]
    assert "Cancelado. 1 cópia(s) salva(s)." in page.status.text()


@pytest.mark.parametrize("accepted", [True, False])
def test_signature_is_asked_before(page, folder, tmp_path, monkeypatch, accepted):
    questions = []

    def confirm(_parent, _title, text, _action):
        assert names(folder) == ["foto-sem-metadados.jpg"]  # os outros não esperam a resposta
        questions.append(text)
        return accepted

    monkeypatch.setattr(ui.dialogs, "confirm", confirm)
    page.add_files([signed(tmp_path / "contrato.docx"), picture(tmp_path / "foto.jpg")])
    run(page)
    assert len(questions) == 1 and "contrato.docx" in questions[0]
    assert ("contrato-sem-metadados.docx" in names(folder)) is accepted
    assert ("se perderia" in shown(page)) is not accepted


def test_nothing_happens_without_folder(page, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.dialogs, "ask_directory", lambda *_: "")
    assert not page.run_button.isEnabled()
    page.add_files([picture(tmp_path / "foto.jpg")])
    page.start()
    assert page.stop is None and not list(tmp_path.glob("*sem-metadados*"))


def test_unexpected_error_hides_the_data(page, folder, tmp_path, monkeypatch, caplog):
    def broken(*_, **__):
        raise ValueError("dado do arquivo")

    monkeypatch.setattr(ui.logic, "clean", broken)
    page.add_files([picture(tmp_path / "foto.jpg")])
    with caplog.at_level(logging.DEBUG):
        run(page)
    assert "ValueError" in shown(page) and "dado do arquivo" not in shown(page) + caplog.text
    assert page.status.property("level") == "error"


def test_what_is_left_stands_out(page, tmp_path):
    left = Report("pdf", (), (Finding("Comentários", "3"),), ("Confira.",))
    page._show_report(tmp_path / "a.pdf", tmp_path / "b.pdf", left)
    page._show_report(tmp_path / "c.pdf", tmp_path / "d.pdf", Report("pdf", (), (), ()))
    labels = {label.text(): label.property("level") for label in page.results.findChildren(QLabel)}
    assert labels["Restou:\n• Comentários: 3"] == "warn"
    assert labels["Restou: nada que a ferramenta reconheça."] == ""
    assert labels["Removido: nada encontrado."] == "ok"


def test_missing_ffmpeg_limit_and_shutdown(qtbot, tool_context, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.media, "find_program", lambda _: None)
    monkeypatch.setattr(ui, "MAX_FILES", 1)
    page = ui.CleanerPage(tool_context("limpa_metadados"))
    qtbot.addWidget(page)
    assert any("winget install" in label.text() for label in page.findChildren(QLabel))
    page.add_files([picture(tmp_path / f"{n}.jpg") for n in range(3)])
    assert len(page.paths()) == 1 and "2 ficaram de fora" in page.status.text()
    page.stop = threading.Event()
    page.shutdown()
    assert page.stop.is_set()


@pytest.mark.parametrize(
    ("suffix", "options"),
    [("jpg", {"quality": 90}), ("png", {}), ("webp", {"lossless": True}), ("webp", {})],
)
def test_pixels_and_position_by_pillow(tmp_path, suffix, options):
    source = picture(tmp_path / f"a.{suffix}", **options)
    logic.clean(source, tmp_path / f"b.{suffix}")
    with Image.open(source) as old, Image.open(tmp_path / f"b.{suffix}") as new:
        assert dict(new.getexif()) == {0x0112: 6}
        assert new.tobytes() == old.tobytes()
        turned = ImageOps.exif_transpose(new)
        assert turned.size == (40, 60)
        assert turned.tobytes() == ImageOps.exif_transpose(old).tobytes()


def test_word_file_opens_in_python_docx(tmp_path):
    original = docx.Document()
    original.add_paragraph("Texto do contrato")
    original.core_properties.author = "AUTORA-FICTICIA"
    data = io.BytesIO()
    original.save(data)
    source, copy = tmp_path / "a.docx", tmp_path / "b.docx"
    source.write_bytes(data.getvalue())
    logic.clean(source, copy)
    reopened = docx.Document(str(copy))
    assert [item.text for item in reopened.paragraphs] == ["Texto do contrato"]
    assert not reopened.core_properties.author
