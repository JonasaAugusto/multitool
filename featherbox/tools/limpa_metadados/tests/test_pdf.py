"""Testes da limpeza de PDF. Os documentos são gerados na hora, com dados pessoais fictícios."""

import base64
import io
import json
import multiprocessing
import random
import re
import threading
import time
import zlib
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    DecodedStreamObject,
    DictionaryObject,
    Fit,
    NameObject,
    NumberObject,
    TextStringObject,
)

from .. import logic, pdf
from ..report import Cancelled, CleanError, NeedsConsent

SECRET = b"SEGREDO"  # presente em todo dado fictício
XMP = b"<x:xmpmeta><dc:creator>SEGREDO Fulana</dc:creator></x:xmpmeta>"
IMAGES = {
    name: base64.b64decode(data)
    for name, data in json.loads(
        Path(__file__).with_name("imagens.json").read_text("utf-8")
    ).items()
}


def name(text):
    return NameObject(text)


def dictionary(**entries):
    return DictionaryObject({name("/" + key): value for key, value in entries.items()})


def stream(data, compress=False, **entries):
    result = DecodedStreamObject()
    result.set_data(data)
    result.update(dictionary(**entries))
    return result.flate_encode() if compress else result


def document(pages=2):
    """PDF sem metadados, com texto, favorito e link."""
    writer = PdfWriter()
    font = writer._add_object(
        dictionary(Type=name("/Font"), Subtype=name("/Type1"), BaseFont=name("/Helvetica"))
    )
    for number in range(1, pages + 1):
        page = writer.add_blank_page(200, 200)
        page[name("/Resources")] = dictionary(Font=dictionary(F1=font))
        text = b"BT /F1 12 Tf 20 100 Td (Pagina %d) Tj ET" % number
        page[name("/Contents")] = writer._add_object(stream(text, compress=True))
    writer.add_outline_item(title="Capítulo", page_number=pages - 1)
    writer.add_annotation(0, Link(rect=(0, 0, 50, 50), url="https://exemplo.invalid/"))
    writer.add_annotation(
        0, Link(rect=(0, 60, 50, 90), target_page_index=pages - 1, fit=Fit("/Fit"))
    )
    writer.metadata = None
    return writer


def dirty(writer):
    """Põe dados pessoais em todos os lugares de metadado."""
    xmp = {"Type": name("/Metadata"), "Subtype": name("/XML")}
    writer.add_metadata({"/Author": "SEGREDO Fulana", "/Company": "SEGREDO Ltda"})
    writer._file_identifiers = ArrayObject([ByteStringObject(b"SEGREDO-id")] * 2)
    root, page = writer.root_object, writer.pages[0]
    root[name("/Metadata")] = writer._add_object(stream(XMP, **xmp))
    page[name("/Metadata")] = writer._add_object(stream(XMP, compress=True, **xmp))
    private = dictionary(Private=TextStringObject("SEGREDO projeto"))
    page[name("/PieceInfo")] = dictionary(Programa=private)
    page[name("/LastModified")] = TextStringObject("D:20240131 SEGREDO")
    form = stream(b"", Type=name("/XObject"), Subtype=name("/Form"))
    form[name("/PTEX.FileName")] = TextStringObject("C:/Users/SEGREDO/tese.pdf")
    form[name("/PTEX.InfoDict")] = dictionary(Author=TextStringObject("SEGREDO"))
    page["/Resources"][name("/XObject")] = dictionary(Fm=writer._add_object(form))
    # soltos: um sozinho, uma corrente e um par que se cita
    writer._add_object(stream(b"SEGREDO solto"))
    last = writer._add_object(stream(b"SEGREDO no fim da corrente", compress=True))
    writer._add_object(dictionary(Next=last, Nome=TextStringObject("SEGREDO")))
    first, second = dictionary(Nome=TextStringObject("SEGREDO")), dictionary()
    second[name("/Volta")] = writer._add_object(first)
    first[name("/Ida")] = writer._add_object(second)
    return writer


def saved(writer):
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def personal(data):
    """Quantas vezes os dados fictícios aparecem, também em hexadecimal e em UTF-16."""
    data = everything(data)
    forms = (SECRET, SECRET.hex().encode(), SECRET.decode().encode("utf-16-be"))
    return sum(data.count(form) for form in forms)


def everything(data):
    """Os bytes do PDF e os de todos os fluxos, descomprimidos."""
    parts = [data]
    for found in re.finditer(rb"stream\r?\n", data):
        try:
            parts.append(zlib.decompressobj().decompress(data[found.end() :]))
        except zlib.error:
            continue
    return b"\n".join(parts)


def clean(tmp_path, data, **options):
    """Limpa no próprio processo, como faz o processo separado, e confere o original."""
    source, partial = tmp_path / "doc.pdf", tmp_path / "copia.pdf"
    source.write_bytes(data)
    partial.unlink(missing_ok=True)
    try:
        report = pdf.rewrite(source, partial, options.get("accept_loss", False))
    finally:
        assert source.read_bytes() == data
    return partial.read_bytes(), report


def names(findings):
    return {finding.name for finding in findings}


def test_nothing_personal_is_left_even_inside_the_streams(tmp_path):
    data = saved(dirty(document()))
    assert personal(data) >= 14
    result, report = clean(tmp_path, data)
    assert not personal(result)
    assert report.kind == "pdf"
    assert names(report.removed) >= {
        "Autor",
        "Propriedade /Company",
        "Identificador do arquivo",
        "XMP",
        "Dados privados do programa",
        "Data de alteração",
        "Dados do TeX sobre o arquivo de origem",
    }
    assert pdf.CONTENT in report.warnings


def test_document_still_works(tmp_path):
    data = saved(dirty(document(3)))
    result, _report = clean(tmp_path, data)
    before, after = PdfReader(io.BytesIO(data)), PdfReader(io.BytesIO(result), strict=True)
    texts = [page.extract_text() for page in after.pages]
    assert (
        texts
        == [page.extract_text() for page in before.pages]
        == [
            "Pagina 1",
            "Pagina 2",
            "Pagina 3",
        ]
    )
    assert after.outline[0].title == "Capítulo"
    assert after.get_destination_page_number(after.outline[0]) == 2
    site, inner = (item.get_object() for item in after.pages[0]["/Annots"])
    assert site["/A"]["/URI"] == "https://exemplo.invalid/"
    assert inner["/Dest"][0].get_object() == after.pages[2]
    assert after.metadata is None and after.xmp_metadata is None
    _again, second = clean(tmp_path, result)
    assert second.removed == ()


def test_file_bigger_than_the_reading_buffer(tmp_path):
    writer = dirty(document())
    noise = random.Random(1).randbytes(400_000)
    for page in writer.pages:
        page[name("/Contents")] = writer._add_object(stream(noise))
    result, _report = clean(tmp_path, saved(writer))
    assert result.count(noise) == 2 and not personal(result)


def test_previous_version_cannot_be_recovered(tmp_path):
    """A gravação incremental guarda a versão antiga inteira no começo do arquivo."""
    old = document()
    contents = old.pages[0]["/Contents"].indirect_reference.idnum
    old._objects[contents - 1] = stream(b"BT /F1 12 Tf 20 100 Td (SEGREDO demitido) Tj ET")
    old.add_metadata({"/Author": "SEGREDO Fulana"})
    first = saved(old)
    update = PdfWriter(io.BytesIO(first), incremental=True)
    update.pages[0]["/Contents"].set_data(b"BT /F1 12 Tf 20 100 Td (Texto novo) Tj ET")
    update.add_metadata({"/Author": "SEGREDO Beltrana"})
    data = saved(update)
    assert data.startswith(first) and data.count(b"%%EOF") == 2
    result, report = clean(tmp_path, data)
    assert not personal(result)
    assert result.count(b"%%EOF") == 1 and result.count(b"startxref") == 1
    assert b"/Prev" not in result
    assert PdfReader(io.BytesIO(result)).pages[0].extract_text() == "Texto novo"
    assert "Versões anteriores ou índice em partes" in names(report.removed)


def test_deleted_page_still_quoted_by_a_link_is_removed(tmp_path):
    writer = document(3)
    secret = writer.pages[2]
    secret[name("/Contents")] = writer._add_object(stream(b"(SEGREDO) Tj"))
    pages = writer.root_object["/Pages"]
    pages[name("/Kids")] = ArrayObject(pages["/Kids"][:2])
    pages[name("/Count")] = NumberObject(2)
    data = saved(writer)
    assert SECRET in data and len(PdfReader(io.BytesIO(data)).pages) == 2
    result, report = clean(tmp_path, data)
    assert not personal(result)
    assert "Página apagada" in names(report.removed) and pdf.OLD_PAGES in report.warnings


def test_resource_called_metadata_is_content(tmp_path):
    writer = document()
    form = stream(b"0 0 9 9 re f", Type=name("/XObject"), Subtype=name("/Form"))
    writer.pages[0]["/Resources"][name("/XObject")] = dictionary(Metadata=writer._add_object(form))
    result, report = clean(tmp_path, saved(writer))
    assert b"0 0 9 9 re f" in result and report.removed == ()


def signed():
    writer = document()
    signature = dictionary(
        Type=name("/Sig"),
        Name=TextStringObject("SEGREDO Fulana"),
        Contents=ByteStringObject(b"SEGREDO certificado"),
        ByteRange=ArrayObject([NumberObject(0)] * 4),
    )
    reference = writer._add_object(signature)
    sig_field = dictionary(FT=name("/Sig"), T=TextStringObject("Assinatura1"), V=reference)
    writer.root_object[name("/AcroForm")] = dictionary(
        Fields=ArrayObject([writer._add_object(sig_field)]), SigFlags=NumberObject(3)
    )
    writer.root_object[name("/Perms")] = dictionary(DocMDP=reference)
    return saved(writer)


def test_signed_needs_consent_and_then_loses_the_signature(tmp_path):
    with pytest.raises(NeedsConsent, match="assinatura digital"):
        clean(tmp_path, signed())
    result, report = clean(tmp_path, signed(), accept_loss=True)
    assert not personal(result) and b"/SigFlags" not in result
    assert "Assinatura digital" in names(report.removed) and pdf.UNSIGNED in report.warnings


def locked(user_password):
    writer = document()
    writer.encrypt(user_password, "dona", algorithm="RC4-128")
    return saved(writer)


@pytest.mark.parametrize("user_password", ["ficticia", ""])
def test_password_is_refused(tmp_path, user_password):
    with pytest.raises(CleanError, match="cópia sem senha"):
        clean(tmp_path, locked(user_password))


def test_cut_file_is_refused_at_any_point(tmp_path):
    data = saved(dirty(document()))
    for size in range(20, len(data) - 8, 97):
        with pytest.raises(CleanError, match="cortado"):
            clean(tmp_path, data[:size])
        assert not (tmp_path / "copia.pdf").exists()


def test_damaged_file_never_leaks_nor_raises_another_error(tmp_path):
    data = saved(dirty(document()))
    repaired = 0
    for position in range(10, len(data), 41):
        broken = bytearray(data)
        broken[position] ^= 0x15
        try:
            _result, report = clean(tmp_path, bytes(broken))
        except CleanError as error:
            assert "SEGREDO" not in str(error)
            continue
        repaired += pdf.DAMAGED in report.warnings
    assert repaired


def test_damaged_copy_is_refused(tmp_path, monkeypatch):
    original = PdfWriter.write

    def wrong(self, output):
        buffer = io.BytesIO()
        original(self, buffer)
        output.write(buffer.getvalue().replace(b"/MediaBox [ 0.0", b"/MediaBox [ 1.0", 1))

    monkeypatch.setattr(PdfWriter, "write", wrong)
    with pytest.raises(CleanError, match="conferência"):
        clean(tmp_path, saved(document()))


# -- imagens -----------------------------------------------------------------
def with_images(*pictures):
    """Uma página por imagem; cada imagem é (dados, filtro)."""
    writer = document(len(pictures))
    for page, (data, filters) in zip(writer.pages, pictures, strict=True):
        image = stream(data, Type=name("/XObject"), Subtype=name("/Image"), Filter=filters)
        image.update(dictionary(Width=NumberObject(40), Height=NumberObject(24)))
        page["/Resources"][name("/XObject")] = dictionary(Im=writer._add_object(image))
    return saved(writer)


def test_jpeg_inside_the_document_is_cleaned_without_recompression(tmp_path):
    base = IMAGES["jpeg_simples"]
    comment = b"\xff\xfe\x00\x12SEGREDO Fulana!!"
    photo = base[:20] + comment + base[20:]
    dct = name("/DCTDecode")
    data = with_images((photo, dct), (photo + b"SEGREDO", ArrayObject([dct])), (base, dct))
    assert personal(data) == 3
    result, report = clean(tmp_path, data)
    assert not personal(result) and result.count(base) == 3
    details = {finding.name: finding.detail for finding in report.removed}
    assert details["Comentário, em imagem do PDF"] == "2 imagens"
    assert "Dados depois do fim da imagem, em imagem do PDF" in details
    assert "Perfil de cor, em imagem do PDF" in names(report.remaining)


def test_image_that_the_cleaner_refuses_is_kept_and_listed(tmp_path):
    broken = b"\xff\xd8\xff\xe0 isto nao e um JPEG"
    result, report = clean(tmp_path, with_images((broken, name("/DCTDecode"))))
    assert broken in result
    assert [(f.name, f.detail) for f in report.remaining] == [
        ("Imagem que não foi limpa por dentro", "1 imagem")
    ]


# -- o que restou ------------------------------------------------------------
def test_what_stays_is_listed(tmp_path):
    writer = document()
    root, page = writer.root_object, writer.pages[0]
    text = TextStringObject
    for author in ("Fulana Teste", "Fulana Teste", "Beltrano"):
        note = dictionary(
            Type=name("/Annot"),
            Subtype=name("/Text"),
            Rect=ArrayObject([NumberObject(0)] * 4),
            T=text(author),
            Contents=text("nota"),
        )
        page["/Annots"].append(writer._add_object(note))
    writer.add_attachment("planilha.xlsx", b"conteudo")
    page[name("/AA")] = dictionary(O=dictionary(S=name("/JavaScript"), JS=text("app.beep()")))
    filled = dictionary(FT=name("/Tx"), T=text("nome"), V=text("Fulana"))
    root[name("/AcroForm")] = dictionary(
        Fields=ArrayObject([writer._add_object(filled)]), XFA=text("<xfa/>")
    )
    layer = writer._add_object(dictionary(Type=name("/OCG"), Name=text("Rascunho")))
    root[name("/OCProperties")] = dictionary(OCGs=ArrayObject([layer]), D=dictionary())
    root[name("/OpenAction")] = dictionary(S=name("/GoToR"), F=text("C:/Users/fulana/b.pdf"))
    root[name("/EmpresaDados")] = text("interno")
    page[name("/PedidoInterno")] = text("123")
    hidden = writer._add_object(dictionary(Type=name("/Page"), Resources=dictionary()))
    root["/Names"][name("/Templates")] = dictionary(Names=ArrayObject([text("modelo"), hidden]))
    picture = stream(b"jp2", Subtype=name("/Image"), Filter=name("/JPXDecode"))
    page["/Resources"][name("/XObject")] = dictionary(Im=writer._add_object(picture))
    result, report = clean(tmp_path, saved(writer))
    assert {(finding.name, finding.detail) for finding in report.remaining} == {
        ("Comentários", "2, de Fulana Teste"),
        ("Comentários", "1, de Beltrano"),
        ("Arquivo anexado, com os metadados dele", "planilha.xlsx"),
        ("JavaScript", "1 trecho"),
        ("Formulário, com o que foi preenchido", "1 campo"),
        ("Formulário XFA, com dados próprios", ""),
        ("Camada", "Rascunho"),
        ("Vínculo com outro arquivo", "C:/Users/fulana/b.pdf"),
        ("Campo fora do padrão", "/EmpresaDados"),
        ("Campo fora do padrão", "/PedidoInterno"),
        ("Páginas-modelo ocultas", "1"),
        ("Imagem que não foi limpa por dentro", "1 imagem"),
    }
    copy = PdfReader(io.BytesIO(result))
    assert copy.attachments["planilha.xlsx"] == [b"conteudo"]
    assert copy.get_fields()["nome"].value == "Fulana"


def test_plain_document_leaves_nothing_behind(tmp_path):
    assert clean(tmp_path, saved(document()))[1].remaining == ()


# -- processo separado -------------------------------------------------------
def test_logic_cleans_in_another_process(tmp_path):
    source, partial = tmp_path / "doc.pdf", tmp_path / "copia.pdf"
    source.write_bytes(saved(dirty(document())))
    report = logic.clean(source, partial)
    assert report.kind == "pdf" and not personal(partial.read_bytes())
    assert not multiprocessing.active_children()


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (signed, NeedsConsent),
        (lambda: locked("ficticia"), CleanError),
        (lambda: saved(document())[:-300], CleanError),
    ],
)
def test_refusal_leaves_only_the_original(tmp_path, data, error):
    source = tmp_path / "doc.pdf"
    source.write_bytes(data())
    with pytest.raises(error):
        logic.clean(source, tmp_path / "copia.pdf")
    assert [path.name for path in tmp_path.iterdir()] == ["doc.pdf"]


def test_file_and_name_must_agree(tmp_path):
    (tmp_path / "doc.jpg").write_bytes(saved(document()))
    with pytest.raises(CleanError, match=r"é PDF, mas a extensão é \.jpg.*\.pdf"):
        logic.clean(tmp_path / "doc.jpg", tmp_path / "copia")
    (tmp_path / "doc.pdf").write_bytes(b"texto comum")
    with pytest.raises(CleanError, match="não contém um arquivo PDF"):
        logic.clean(tmp_path / "doc.pdf", tmp_path / "copia")


def test_memory_and_time_have_a_limit(tmp_path):
    source, partial = tmp_path / "doc.pdf", tmp_path / "copia.pdf"
    writer = document()
    writer.root_object[name("/Extra")] = writer._add_object(stream(bytes(60 * 1024 * 1024)))
    source.write_bytes(saved(writer))
    del writer
    with pytest.raises(CleanError, match="memória demais"):
        pdf.clean_pdf(source, partial, memory=120 * 1024 * 1024)
    partial.unlink(missing_ok=True)
    with pytest.raises(CleanError, match="tempo máximo"):
        pdf.clean_pdf(source, partial, seconds=0)
    assert not multiprocessing.active_children()


class CancelOnceRunning(threading.Event):
    """Cancela assim que o processo existe, sem depender da velocidade do computador."""

    def is_set(self) -> bool:
        if multiprocessing.active_children():
            self.set()
        return super().is_set()


def test_cancel_stops_the_process(tmp_path):
    source, partial = tmp_path / "doc.pdf", tmp_path / "copia.pdf"
    source.write_bytes(saved(document()))
    start = time.monotonic()
    with pytest.raises(Cancelled):
        logic.clean(source, partial, cancel=CancelOnceRunning())
    assert time.monotonic() - start < 15
    assert not partial.exists() and not multiprocessing.active_children()


def test_limits_of_the_library_are_not_called_damage(tmp_path):
    writer = document()
    writer.root_object[name("/Extra")] = ArrayObject([NumberObject(1)] * 100_001)
    with pytest.raises(CleanError, match="memória demais"):
        clean(tmp_path, saved(writer))


def test_too_big(tmp_path, monkeypatch):
    (tmp_path / "doc.pdf").write_bytes(saved(document()))
    monkeypatch.setattr(pdf, "MAX_BYTES", 100)
    with pytest.raises(CleanError, match="300 MB"):
        logic.clean(tmp_path / "doc.pdf", tmp_path / "copia.pdf")
