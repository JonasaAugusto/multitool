"""Linha de comando: lote, destinos, relatório e códigos de saída. Só arquivos gerados na hora."""

import base64
import io
import json
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

from .. import cli, logic
from ..report import Cancelled


@pytest.fixture
def photo(tmp_path):
    """Um JPEG com comentário fictício."""
    text = Path(__file__).with_name("imagens.json").read_text("utf-8")
    data = base64.b64decode(json.loads(text)["jpeg_simples"])
    path = tmp_path / "foto.jpg"
    path.write_bytes(data[:2] + b"\xff\xfe\x00\x08SEGRED" + data[2:])
    return path


@pytest.fixture
def document(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.add_metadata({"/Author": "AUTORA-FICTICIA"})
    path = tmp_path / "doc.pdf"
    with path.open("wb") as stream:
        writer.write(stream)
    return path


@pytest.fixture
def output(tmp_path):
    folder = tmp_path / "limpos"
    folder.mkdir()
    return folder


def files(folder):
    return sorted(path.name for path in folder.iterdir())


def signed(path: Path) -> Path:
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    origin = "http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/origin"
    package = "http://schemas.openxmlformats.org/package/2006/"
    parts = {
        "[Content_Types].xml": f'<Types xmlns="{package}content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Override PartName="/word/document.xml" ContentType="{main}"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{package}relationships">'
        f'<Relationship Id="r1" Type="{office}" Target="word/document.xml"/>'
        f'<Relationship Id="r2" Type="{origin}" Target="_xmlsignatures/origin.sigs"/>'
        "</Relationships>",
        "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body/></w:document>',
        "_xmlsignatures/origin.sigs": "",
    }
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    path.write_bytes(data.getvalue())
    return path


def test_photo_and_pdf_in_one_call(photo, document, output, capsys):
    before = photo.read_bytes(), document.read_bytes()
    args = ["limpar", str(photo), str(document), "--pasta", str(output), "--json"]
    assert cli.main(args) == 0
    first, second = json.loads(capsys.readouterr().out)
    assert first["tipo"] == "jpeg" and second["tipo"] == "pdf"
    assert "AUTORA-FICTICIA" in [item["detalhe"] for item in second["removido"]]
    assert first["removido"] and first["avisos"]
    assert [item["nome"] for item in first["restou"]] == ["Perfil de cor"]
    assert files(output) == ["doc-sem-metadados.pdf", "foto-sem-metadados.jpg"]
    assert b"SEGRED" not in (output / "foto-sem-metadados.jpg").read_bytes()
    assert "/Author" not in (PdfReader(second["destino"]).metadata or {})
    assert (photo.read_bytes(), document.read_bytes()) == before


def test_bad_file_does_not_stop_the_others(photo, tmp_path, output, capsys):
    bad = tmp_path / "ruim.png"
    bad.write_bytes(b"nada")
    missing = tmp_path / "nao-existe.pdf"
    args = ["limpar", str(bad), str(missing), str(photo), "--pasta", str(output)]
    assert cli.main(args) == 1
    shown = capsys.readouterr()
    assert "ruim.png" in shown.err and "não existe" in shown.err
    assert "Removido:" in shown.out and "Restou:" in shown.out and "Aviso:" in shown.out
    assert files(output) == ["foto-sem-metadados.jpg"]


def test_same_name_in_two_folders(photo, tmp_path, output):
    other = tmp_path / "outra" / "FOTO.jpg"
    other.parent.mkdir()
    other.write_bytes(photo.read_bytes())
    args = ["limpar", str(photo), str(other), str(photo), "--pasta", str(output)]
    assert cli.main(args) == 0  # o repetido só é limpo uma vez
    assert files(output) == ["FOTO-sem-metadados (2).jpg", "foto-sem-metadados.jpg"]


def test_without_destination_nothing_is_written(photo, tmp_path, capsys):
    assert cli.main(["limpar", str(photo)]) == 0
    shown = capsys.readouterr().out
    assert "Sairia:" in shown and "Ficaria" in shown and "Nada foi gravado" in shown
    assert files(tmp_path) == ["foto.jpg"]


def test_existing_file_and_originals(photo, tmp_path, capsys):
    target = tmp_path / "pronta.jpg"
    target.write_bytes(b"antiga")
    args = ["limpar", str(photo), "--saida", str(target)]
    assert cli.main(args) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_bytes() == b"antiga"
    assert cli.main([*args, "--substituir"]) == 0 and target.read_bytes() != b"antiga"

    before = photo.read_bytes()
    assert cli.main(["limpar", str(photo), "--saida", str(photo), "--substituir"]) == 1
    assert "originais" in capsys.readouterr().err and photo.read_bytes() == before
    second = tmp_path / "foto-sem-metadados.jpg"  # o nome que a cópia da primeira teria
    second.write_bytes(before)
    args = ["limpar", str(photo), str(second), "--pasta", str(tmp_path), "--substituir"]
    assert cli.main(args) == 1
    assert second.read_bytes() == before


def test_signature_needs_the_option(tmp_path, output, capsys):
    source = signed(tmp_path / "contrato.docx")
    args = ["limpar", str(source), "--pasta", str(output)]
    assert cli.main(args) == 1
    assert "--aceitar-perda" in capsys.readouterr().err and files(output) == []
    assert cli.main([*args, "--aceitar-perda"]) == 0
    assert files(output) == ["contrato-sem-metadados.docx"]


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["limpar"],
        ["limpar", "a.jpg", "b.jpg", "--saida", "c.jpg"],
        ["limpar", "a.jpg", "--saida", "c.png"],
        ["limpar", "a.jpg", "--pasta", "pasta-que-nao-existe"],
        ["limpar", "a.jpg", "--pasta", ".", "--saida", "c.jpg"],
    ],
)
def test_wrong_use(options):
    with pytest.raises(SystemExit) as caught:
        cli.main(options)
    assert caught.value.code == 2


def test_cancel_shows_what_was_already_saved(photo, document, output, monkeypatch, capsys):
    real = logic.clean

    def clean(source, partial, **options):
        if source == document:
            raise Cancelled
        return real(source, partial, **options)

    monkeypatch.setattr(logic, "clean", clean)
    assert cli.main(["limpar", str(photo), str(document), "--pasta", str(output)]) == 1
    shown = capsys.readouterr()
    assert "Salvo em" in shown.out and "Cancelado" in shown.err
    assert files(output) == ["foto-sem-metadados.jpg"]


def test_unexpected_error_does_not_show_data():
    assert "segredo" not in logic.explain(ValueError("segredo"))
    assert "a.jpg já existe" in logic.explain(FileExistsError(17, "existe", "C:/x/a.jpg"))
    assert "disco cheio" in logic.explain(OSError(28, "disco cheio"))
