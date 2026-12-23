"""Testes da limpeza de DOCX, XLSX e PPTX. Os documentos são montados na hora, com zipfile."""

import base64
import io
import json
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from .. import logic, office
from ..report import CleanError, NeedsConsent

SECRET = b"SEGREDO"  # presente em todo dado fictício
IMAGES = {
    name: base64.b64decode(data)
    for name, data in json.loads(
        Path(__file__).with_name("imagens.json").read_text("utf-8")
    ).items()
}
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006"
MAIN = "application/vnd.openxmlformats-officedocument"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = f'xmlns:r="{OFFICE}/relationships"'
KINDS = {
    "docx": (
        "word/document.xml",
        "wordprocessingml.document",
        {
            "word/document.xml": f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>Olá</w:t>'
            "</w:r></w:p></w:body></w:document>",
        },
    ),
    "xlsx": (
        "xl/workbook.xml",
        "spreadsheetml.sheet",
        {
            "xl/workbook.xml": f'<workbook xmlns="{S}" {R}><sheets>'
            '<sheet name="Plan1" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{S}"><sheetData><row r="1">'
            '<c r="A1"><v>42</v></c></row></sheetData></worksheet>',
        },
    ),
    "pptx": (
        "ppt/presentation.xml",
        "presentationml.presentation",
        {
            "ppt/presentation.xml": f'<p:presentation xmlns:p="{P}"/>',
            "ppt/slides/slide1.xml": f'<p:sld xmlns:p="{P}"><p:cSld/></p:sld>',
        },
    ),
}
PROPERTIES = {
    "docProps/core.xml": f'<cp:coreProperties xmlns:cp="{PACKAGE}/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/">'
    "<dc:creator>SEGREDO Fulana</dc:creator><cp:lastModifiedBy>SEGREDO B</cp:lastModifiedBy>"
    "<dcterms:created>2024-01-31T12:00:00Z</dcterms:created></cp:coreProperties>",
    "docProps/app.xml": f'<Properties xmlns="{OFFICE}/extended-properties">'
    "<Application>SEGREDO Office</Application><Manager>SEGREDO Gerente</Manager>"
    "<Company>SEGREDO Ltda</Company></Properties>",
    "docProps/custom.xml": f'<Properties xmlns="{OFFICE}/custom-properties" '
    f'xmlns:vt="{OFFICE}/docPropsVTypes"><property fmtid="x" pid="2" name="Projeto">'
    "<vt:lpwstr>SEGREDO X</vt:lpwstr></property></Properties>",
}


def rels(*items):
    """Cada item é (tipo, destino) ou (tipo, destino, "External")."""
    body = "".join(
        f'<Relationship Id="rId{number}" Type="{item[0]}" Target="{item[1]}"'
        + (f' TargetMode="{item[2]}"/>' if len(item) > 2 else "/>")
        for number, item in enumerate(items, 1)
    )
    return f'<Relationships xmlns="{PACKAGE}/relationships">{body}</Relationships>'


def parts(kind, extra=None, properties=PROPERTIES, relations=(), main_type=None):
    """As partes de um documento mínimo, com as propriedades, a miniatura e o que mais vier."""
    main, content_type, body = KINDS[kind]
    links = [(f"{OFFICE}/relationships/officeDocument", main)]
    for name in properties:
        base = {
            "core": f"{PACKAGE}/relationships/metadata/core-properties",
            "app": f"{OFFICE}/relationships/extended-properties",
        }.get(Path(name).stem, f"{OFFICE}/relationships/custom-properties")
        links.append((base, name))
    if properties:
        links.append((f"{PACKAGE}/relationships/metadata/thumbnail", "docProps/thumbnail.jpeg"))
    types = (
        f'<Types xmlns="{PACKAGE}/content-types"><Default Extension="xml" '
        f'ContentType="application/xml"/><Override PartName="/{main}" '
        f'ContentType="{main_type or f"{MAIN}.{content_type}.main+xml"}"/></Types>'
    )
    return {
        "[Content_Types].xml": types,
        "_rels/.rels": rels(*links, *relations),
        **body,
        **properties,
        **({"docProps/thumbnail.jpeg": b"SEGREDO miniatura"} if properties else {}),
        **(extra or {}),
    }


def packed(contents, date=(2024, 1, 31, 12, 0, 0)):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in contents.items():
            package.writestr(zipfile.ZipInfo(name, date), data, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def unpacked(data):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        assert package.testzip() is None
        return {name: package.read(name) for name in package.namelist()}


def clean(tmp_path, kind, data, **options):
    source, partial = tmp_path / f"doc.{kind}", tmp_path / f"copia.{kind}"
    source.write_bytes(data)
    partial.unlink(missing_ok=True)
    try:
        report = logic.clean(source, partial, **options)
    except CleanError:
        assert not partial.exists()
        raise
    finally:
        assert source.read_bytes() == data
    return partial.read_bytes(), report


def names(findings):
    return {finding.name for finding in findings}


# -- propriedades ------------------------------------------------------------
@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_properties_go_and_the_body_stays_identical(tmp_path, kind):
    contents = parts(kind)
    data = packed(contents)
    before = unpacked(data)
    assert b"".join(before.values()).count(SECRET) == 7
    result, report = clean(tmp_path, kind, data)
    after = unpacked(result)
    assert not any(SECRET in part for part in after.values())
    assert list(after) == [name for name in before if "thumbnail" not in name]
    for name in KINDS[kind][2]:
        assert after[name] == before[name]
    assert b"thumbnail" not in after["_rels/.rels"] and b"core.xml" in after["_rels/.rels"]
    assert report.kind == kind and office.CONTENT in report.warnings
    details = {finding.name: finding.detail for finding in report.removed}
    assert details["Autor"] == "SEGREDO Fulana" and details["Empresa"] == "SEGREDO Ltda"
    assert details["Gerente"] == "SEGREDO Gerente"
    assert details["Propriedade Projeto"] == "SEGREDO X"
    assert {"Miniatura da primeira página", "Data de criação"} <= details.keys()
    again, second = clean(tmp_path, kind, result)
    assert again == result and second.removed == ()


def test_dates_comments_and_extra_fields_of_the_zip_go(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        for name, data in parts("docx").items():
            info = zipfile.ZipInfo(name, (2024, 1, 31, 12, 0, 0))
            info.comment, info.extra = b"SEGREDO", struct.pack("<HH", 0x9999, 7) + b"SEGREDO"
            package.writestr(info, data)
        package.comment = b"SEGREDO"
    result, report = clean(tmp_path, "docx", buffer.getvalue())
    assert SECRET not in result  # tudo está sem compressão
    with zipfile.ZipFile(io.BytesIO(result)) as package:
        assert {entry.date_time for entry in package.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        assert {entry.compress_type for entry in package.infolist()} == {zipfile.ZIP_STORED}
    assert "Datas de gravação das partes internas" in names(report.removed)


def test_properties_in_another_place_are_found_by_the_relation(tmp_path):
    odd = "package/services/metadata/core-properties/abc.psmdcp"
    relation = (f"{PACKAGE}/relationships/metadata/core-properties", f"/{odd}")
    contents = parts("docx", {odd: PROPERTIES["docProps/core.xml"]}, {}, [relation])
    result, report = clean(tmp_path, "docx", packed(contents))
    assert SECRET not in unpacked(result)[odd] and "Autor" in names(report.removed)


def test_property_relation_cannot_erase_the_body(tmp_path):
    relation = (f"{PACKAGE}/relationships/metadata/core-properties", "word/document.xml")
    with pytest.raises(CleanError, match="malformado"):
        clean(tmp_path, "docx", packed(parts("docx", relations=[relation])))


def test_signed_needs_consent_and_then_loses_the_signature(tmp_path):
    origin = f"{PACKAGE}/relationships/digital-signature/origin"
    extra = {"_xmlsignatures/origin.sigs": b"", "_xmlsignatures/sig1.xml": "<a>SEGREDO</a>"}
    contents = parts("docx", extra, relations=[(origin, "_xmlsignatures/origin.sigs")])
    override = '<Override PartName="/_xmlsignatures/sig1.xml" ContentType="x/y"/></Types>'
    types = contents["[Content_Types].xml"].replace("</Types>", override)
    data = packed(contents | {"[Content_Types].xml": types})
    with pytest.raises(NeedsConsent, match="assinatura digital"):
        clean(tmp_path, "docx", data)
    result, report = clean(tmp_path, "docx", data, accept_loss=True)
    after = unpacked(result)
    assert not any("_xmlsignatures" in name or SECRET in part for name, part in after.items())
    assert b"_xmlsignatures" not in after["[Content_Types].xml"] + after["_rels/.rels"]
    assert "Assinatura digital" in names(report.removed) and office.UNSIGNED in report.warnings


# -- imagens -----------------------------------------------------------------
def png_text(text):
    body = b"tEXt" + text
    return struct.pack(">I", len(text)) + body + struct.pack(">I", zlib.crc32(body))


def test_pictures_are_cleaned_and_the_refused_ones_listed(tmp_path):
    jpeg, png = IMAGES["jpeg_simples"], IMAGES["png_transparente"]
    comment = b"\xff\xfe\x00\x12SEGREDO Fulana!!"
    broken = b"\xff\xd8\xff\xe0 isto nao e um JPEG"
    extra = {
        "word/media/image1.jpg": jpeg[:20] + comment + jpeg[20:],
        "word/media/image2.png": png[:33] + png_text(b"Author\0SEGREDO") + png[33:],
        "word/media/image3.jpeg": broken,
        "word/media/image4.emf": b"desenho do Windows",
    }
    result, report = clean(tmp_path, "docx", packed(parts("docx", extra)))
    after = unpacked(result)
    assert after["word/media/image1.jpg"] == jpeg and after["word/media/image2.png"] == png
    assert after["word/media/image3.jpeg"] == broken
    assert after["word/media/image4.emf"] == b"desenho do Windows"
    details = {finding.name: finding.detail for finding in report.removed}
    assert details["Comentário, em imagem do documento"] == "1 imagem"
    assert ("Imagem ou mídia que não foi limpa por dentro", "2 arquivos") in {
        (finding.name, finding.detail) for finding in report.remaining
    }


# -- o que restou ------------------------------------------------------------
def remaining(tmp_path, kind, extra):
    data = packed(parts(kind, extra))
    before, (result, report) = unpacked(data), clean(tmp_path, kind, data)
    after = unpacked(result)
    assert all(after[name] == before[name] for name in extra)
    return {(finding.name, finding.detail) for finding in report.remaining}


def test_plain_documents_leave_nothing_behind(tmp_path):
    for kind in KINDS:
        assert remaining(tmp_path, kind, {}) == set()


def test_word_comments_revisions_and_the_rest_are_listed(tmp_path):
    w = f'xmlns:w="{W}"'
    change = '<w:{0} w:id="1" w:author="{1}" w:date="2024-01-31T12:00:00Z"/>'
    link = f"{OFFICE}/relationships/"
    found = remaining(
        tmp_path,
        "docx",
        {
            "word/comments.xml": f'<w:comments {w}><w:comment w:id="0" w:author="Fulana Teste"/>'
            '<w:comment w:id="1" w:author="Fulana Teste"/><w:comment w:id="2"/></w:comments>',
            "word/header1.xml": f"<w:hdr {w}>{change.format('ins', 'Beltrano')}"
            f"{change.format('del', 'Beltrano')}</w:hdr>",
            "word/people.xml": '<x:people xmlns:x="u"><x:person x:author="Fulana Teste"/>'
            '<x:person x:author="Sicrana"/></x:people>',
            "word/settings.xml": f'<w:settings {w}><w:rsids><w:rsid w:val="00A1"/></w:rsids>'
            '<w:docVars><w:docVar w:name="Cliente" w:val="x"/></w:docVars></w:settings>',
            "word/_rels/settings.xml.rels": rels(
                (link + "attachedTemplate", "file:///C:/Users/fulana/m.dotx", "External"),
                (link + "hyperlink", "https://exemplo.invalid", "External"),
                (link + "image", "media/a.png"),
            ),
            "word/embeddings/tabela.xlsx": b"outro arquivo",
            "customXml/item1.xml": "<a/>",
            "docMetadata/LabelInfo.xml": "<a/>",
        },
    )
    assert found == {
        ("Comentários", "2, de Fulana Teste"),
        ("Comentários", "1"),
        ("Revisões", "2, de Beltrano"),
        ("Pessoa na lista de autores", "Sicrana"),
        ("Código de sessão de edição (rsid)", "1"),
        ("Variável do documento", "Cliente"),
        ("Vínculo externo", "file:///C:/Users/fulana/m.dotx"),
        ("Arquivo incorporado, com os metadados dele", "tabela.xlsx"),
        ("Dados XML personalizados", "1"),
        ("Rótulo de confidencialidade da empresa", "1"),
    }


def test_excel_comments_hidden_sheets_and_folder_are_listed(tmp_path):
    workbook = KINDS["xlsx"][2]["xl/workbook.xml"]
    extra = (
        '<x:absPath xmlns:x="u" url="C:\\Users\\fulana\\"/><sheets>'
        '<sheet name="Salários" sheetId="2" state="veryHidden"/>'
    )
    found = remaining(
        tmp_path,
        "xlsx",
        {
            "xl/workbook.xml": workbook.replace("<sheets>", extra),
            "xl/comments1.xml": f'<comments xmlns="{S}"><authors><author>Fulana &amp; Cia</author>'
            '<author>tc={1}</author></authors><commentList><comment ref="A1" authorId="0"/>'
            '<comment ref="A2" authorId="1"/></commentList></comments>',
            "xl/threadedComments/threadedComment1.xml": '<t xmlns="u">'
            '<threadedComment ref="A2" personId="{P}"/></t>',
            "xl/persons/person.xml": '<l xmlns="u"><person displayName="Beltrano" id="{P}"/></l>',
            "xl/pivotCache/pivotCacheDefinition1.xml": f'<pivotCacheDefinition xmlns="{S}" '
            'refreshedBy="Sicrana"/>',
        },
    )
    assert found == {
        ("Pasta em que foi salvo", "C:\\Users\\fulana\\"),
        ("Planilha oculta", "Salários"),
        ("Comentários", "1, de Fulana & Cia"),
        ("Comentários", "1, de Beltrano"),
        ("Quem atualizou a tabela dinâmica", "Sicrana"),
    }


def test_powerpoint_comments_notes_and_hidden_slides_are_listed(tmp_path):
    p = f'xmlns:p="{P}"'
    found = remaining(
        tmp_path,
        "pptx",
        {
            "ppt/commentAuthors.xml": f'<p:cmAuthorLst {p}><p:cmAuthor id="0" name="Fulana"/>'
            '<p:cmAuthor id="1" name="Beltrano"/></p:cmAuthorLst>',
            "ppt/comments/comment1.xml": f'<p:cmLst {p}><p:cm authorId="0"/></p:cmLst>',
            "ppt/slides/slide2.xml": f'<p:sld {p} show="0"><p:cNvPr id="1" name="a" '
            'descr="C:/Users/fulana/foto.jpg"/></p:sld>',
            "ppt/notesSlides/notesSlide1.xml": f"<p:notes {p}/>",
        },
    )
    assert found == {
        ("Comentários", "1, de Fulana"),
        ("Pessoa na lista de autores", "Beltrano"),
        ("Slide oculto", "1"),
        ("Texto alternativo de imagem", "1"),
        ("Anotações do apresentador", "1"),
    }


def test_part_too_big_to_examine_is_copied_and_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "MAX_XML", 2000)
    monkeypatch.setattr(office._Package.read, "__defaults__", (2000,))
    notes = {"word/footnotes.xml": f'<w:footnotes xmlns:w="{W}">{" " * 3000}</w:footnotes>'}
    assert remaining(tmp_path, "docx", notes) == {
        ("Parte grande demais para ser examinada", "word/footnotes.xml")
    }


# -- arquivo hostil ----------------------------------------------------------
def test_macros_old_formats_and_password_are_explained(tmp_path):
    macro = "application/vnd.ms-word.document.macroEnabled.main+xml"
    with pytest.raises(CleanError, match="macros"):
        clean(tmp_path, "docx", packed(parts("docx", main_type=macro)))
    with pytest.raises(CleanError, match="macros"):
        clean(tmp_path, "docm", packed(parts("docx", main_type=macro)))
    with pytest.raises(CleanError, match="Formatos antigos"):
        clean(tmp_path, "doc", b"\xd0\xcf\x11\xe0 antigo")
    with pytest.raises(CleanError, match="tem senha"):
        clean(tmp_path, "docx", b"\xd0\xcf\x11\xe0 cifrado")
    with pytest.raises(CleanError, match=r"é XLSX, mas a extensão é \.docx"):
        clean(tmp_path, "docx", packed(parts("xlsx")))
    with pytest.raises(CleanError, match="não contém um arquivo DOCX"):
        clean(tmp_path, "docx", packed({"leia.txt": "um ZIP qualquer"}))


@pytest.mark.parametrize(
    "name",
    ["../x", "word/../../x", "/x", "C:/x", "word\\x", "word//x", "word/./x", "WORD/Document.xml"],
)
def test_names_that_escape_or_repeat_are_refused(tmp_path, name):
    data = packed(parts("docx", {name.replace("\\", "\x01"): "a"})).replace(b"d\x01x", b"d\\x")
    with pytest.raises(CleanError, match="nomes repetidos, inválidos"):
        clean(tmp_path, "docx", data)


ENTITIES = (
    '<!DOCTYPE a [<!ENTITY b "ha"><!ENTITY c "&b;&b;&b;&b;"><!ENTITY f SYSTEM "file:///c:/x">]>'
)


@pytest.mark.parametrize(
    "name",
    ["word/document.xml", "docProps/core.xml", "[Content_Types].xml", "_rels/.rels", "x.xml"],
)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_doctype_is_refused_in_any_part(tmp_path, name, encoding):
    contents = parts("docx")
    contents[name] = (ENTITIES + str(contents.get(name, "<a>&c;</a>"))).encode(encoding)
    with pytest.raises(CleanError, match="DOCTYPE"):
        clean(tmp_path, "docx", packed(contents))


def test_bomb_is_stopped_by_what_is_read_not_by_what_is_declared(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "MAX_TOTAL", 3_000_000)
    data = packed(parts("docx", {"word/media/a.bin": bytes(5_000_000)}))
    assert len(data) < 20_000
    lying = data.replace(struct.pack("<I", 5_000_000), struct.pack("<I", 1000))
    for content in (data, lying):
        with pytest.raises(CleanError):
            clean(tmp_path, "docx", content)
    with pytest.raises(CleanError, match="além do limite"):
        clean(tmp_path, "docx", data)


def test_too_many_parts_big_xml_and_encrypted_part(tmp_path, monkeypatch):
    data = packed(parts("docx"))
    flagged = data.replace(b"PK\x01\x02\x14\x00\x14\x00\x00", b"PK\x01\x02\x14\x00\x14\x00\x01")
    assert flagged != data
    with pytest.raises(CleanError, match="protegidos"):
        clean(tmp_path, "docx", flagged)
    monkeypatch.setattr(office, "MAX_PROPERTIES", 100)
    with pytest.raises(CleanError, match="passa de"):
        clean(tmp_path, "docx", data)
    monkeypatch.setattr(office, "MAX_ENTRIES", 5)
    with pytest.raises(CleanError, match="partes demais"):
        clean(tmp_path, "docx", data)


def test_cut_or_damaged_document_is_refused_or_kept_whole(tmp_path):
    data = packed(parts("docx"))
    for size in range(4, len(data), 61):
        with pytest.raises(CleanError):
            clean(tmp_path, "docx", data[:size])
    body = unpacked(data)["word/document.xml"]
    for position in range(4, len(data), 23):
        broken = bytearray(data)
        broken[position] ^= 0x15
        try:
            result, _report = clean(tmp_path, "docx", bytes(broken))
        except CleanError as error:
            assert "SEGREDO" not in str(error)
            continue
        assert unpacked(result)["word/document.xml"] == body


def test_damaged_copy_is_refused(tmp_path, monkeypatch):
    original = office._write

    def wrong(package, draft, partial):
        expected = original(package, draft, partial)
        return expected | {"word/document.xml": b"outro resumo"}

    monkeypatch.setattr(office, "_write", wrong)
    with pytest.raises(CleanError, match="conferência"):
        clean(tmp_path, "docx", packed(parts("docx")))
