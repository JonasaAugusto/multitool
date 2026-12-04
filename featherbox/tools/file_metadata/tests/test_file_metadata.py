import asyncio
import json
import struct
import wave

import pytest
from PIL import Image, PngImagePlugin
from pypdf import PdfWriter

from featherbox.tools.file_metadata import logic
from featherbox.ui import dialogs


def _photo(path):
    exif = Image.Exif()
    exif[0x010F] = "Camera Teste"
    exif[0x9C9B] = "Título XP".encode("utf-16-le") + b"\x00\x00"
    exif[0x8769] = {0x9003: "2026:01:02 10:20:30"}
    exif[0x8825] = {1: "S", 2: (10.0, 30.0, 0.0), 3: "W", 4: (40.0, 15.0, 0.0)}
    Image.new("RGB", (32, 20), "red").save(path, exif=exif)
    return path


def _pdf(path, password=None):
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Title": "Relatório de teste", "/CreationDate": "D:20260102030405Z"})
    if password:
        writer.encrypt(password, algorithm="AES-256")
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def _mp3(path):
    text = b"\x03" + "Canção".encode()
    frame = b"TIT2" + struct.pack(">I", len(text)) + b"\x00\x00" + text
    header = b"ID3\x03\x00\x00" + bytes([0, 0, 0, len(frame)])
    audio = (b"\xff\xfb\x90\x64" + b"\x00" * 413) * 40  # MPEG-1 camada III, 128 kbps, 44,1 kHz
    path.write_bytes(header + frame + audio)
    return path


def _values(report, title):
    return dict(next(s for s in report.sections if s.title == title).items)


def test_photo_exif_and_gps(tmp_path):
    report = logic.extract(_photo(tmp_path / "foto.jpg"))
    assert _values(report, "Imagem")["Dimensões"] == "32 x 20 px"
    exif = _values(report, "EXIF")
    assert exif["Make"] == "Camera Teste" and exif["DateTimeOriginal"].startswith("2026")
    assert exif["XPTitle"] == "Título XP"
    assert report.gps == pytest.approx((-10.5, -40.25))
    assert any("localização" in w for w in report.warnings)


def test_exif_encodings():
    assert logic.decode_exif("Artist", "JoÃ£o") == "João"
    assert logic.decode_exif("Artist", "João") == "João"
    assert logic.decode_exif("UserComment", b"ASCII\x00\x00\x00oi") == "oi"


def test_png_text(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("Autor", "Alguém")
    Image.new("RGB", (4, 4)).save(tmp_path / "a.png", pnginfo=info)
    report = logic.extract(tmp_path / "a.png")
    assert _values(report, "Textos do PNG") == {"Autor": "Alguém"}
    assert "A imagem não tem dados EXIF." in report.warnings


def test_pdf(tmp_path):
    report = logic.extract(_pdf(tmp_path / "a.pdf"))
    assert _values(report, "Documento")["Páginas"] == "1"
    assert "210 x 297 mm" in _values(report, "Documento")["Primeira página"]
    meta = _values(report, "Metadados")
    assert meta["Título"] == "Relatório de teste"
    assert meta["Criado em"] == "02/01/2026 03:04:05 UTC"


def test_protected_pdf(tmp_path):
    path = _pdf(tmp_path / "a.pdf", password="abc")
    with pytest.raises(logic.PasswordError, match="informe"):
        logic.extract(path)
    with pytest.raises(logic.PasswordError, match="incorreta"):
        logic.extract(path, "errada")
    assert _values(logic.extract(path, "abc"), "Metadados")["Título"] == "Relatório de teste"


def test_audio(tmp_path):
    report = logic.extract(_mp3(tmp_path / "a.mp3"))
    assert _values(report, "Tags")["Título"] == "Canção"
    assert _values(report, "Áudio")["Amostragem"] == "44100 Hz"
    with wave.open(str(tmp_path / "b.wav"), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x00" * 32000)
    report = logic.extract(tmp_path / "b.wav")
    assert _values(report, "Áudio")["Duração"] == "0:01.00"
    assert _values(report, "Áudio")["Canais"] == "2"


@pytest.mark.parametrize(
    "name,data",
    [
        ("vazio.pdf", b""),
        ("ruim.pdf", b"%PDF-1.7\nlixo"),
        ("ruim.jpg", b"nao e imagem"),
        ("ruim.mp3", b"nada"),
        ("ruim.flac", b"nada"),
        ("a.xyz", b"x"),
    ],
)
def test_invalid_files(tmp_path, name, data):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(logic.MetadataError):
        logic.extract(tmp_path / name)


def test_missing_file(tmp_path):
    with pytest.raises(logic.MetadataError):
        logic.extract(tmp_path / "nao-existe.pdf")


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    ctx = tool_context("file_metadata")
    page = ctx.app.registry.page_class("file_metadata")(ctx)
    qtbot.addWidget(page)
    bad = tmp_path / "ruim.jpg"
    bad.write_bytes(b"x")
    page.load([_photo(tmp_path / "foto.jpg"), bad])
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
    assert page.tree.topLevelItemCount() == 1
    assert "ruim.jpg" in page.status.text() and "GPS" in page.warning.text()
    assert ctx.app.trash.count_pending() == 0
    page.export_json()
    target = tmp_path / "saida.json"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target
    data = json.loads(target.read_text("utf-8"))
    assert data[0]["GPS"]["Coordenadas"] == "-10.500000, -40.250000"
