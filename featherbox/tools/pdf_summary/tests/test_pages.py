import io
import threading

import pytest
from pypdf import PdfWriter

from .. import logic, pages

FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
A4 = (595, 842)


def stream(body: bytes, extra: bytes = b"") -> bytes:
    return b"<< /Length %d %s >>\nstream\n%s\nendstream" % (len(body), extra, body)


def lines(*texts: str, top: int = 780) -> bytes:
    shown = " 0 -14 Td ".join(f"({text}) Tj" for text in texts)
    return f"BT /F1 11 Tf 50 {top} Td {shown} ET".encode("cp1252")


def image(x: int, y: int, width: int, height: int) -> bytes:
    return b"q %d 0 0 %d %d %d cm /Im Do Q " % (width, height, x, y)


SCAN = image(0, 0, *A4)


def pdf(*contents: bytes, count: int = 0, size=A4, objects=(), page: bytes = b"") -> bytes:
    """PDF mínimo, uma página por conteúdo; /Im é uma imagem cinza e /X o primeiro de objects."""
    first = 5 + len(objects)
    kids = b" ".join(b"%d 0 R" % (first + 2 * i) for i in range(len(contents)))
    body = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, count or len(contents)),
        FONT,
        stream(
            b"\x80",
            b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 "
            b"/ColorSpace /DeviceGray",
        ),
        *objects,
    ]
    for index, content in enumerate(contents):
        body.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R %s /Resources "
            b"<< /Font << /F1 3 0 R >> /XObject << /Im 4 0 R /X 5 0 R >> >> >>"
            % (*size, first + 2 * index + 1, page)
        )
        body.append(stream(content))
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, item in enumerate(body, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(body) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(body) + 1, start)
    return bytes(data)


def bomb() -> bytes:
    """Poucos bytes que levariam horas: cada formulário desenha 20 vezes o seguinte."""
    levels = 9
    forms = []
    for level in range(levels):
        inner = b"/XObject << /X %d 0 R >>" % (6 + level) if level < levels - 1 else b""
        extra = b"/Type /XObject /Subtype /Form /BBox [0 0 595 842] /Resources << %s >>" % inner
        forms.append(stream(b"/X Do " * 20 if inner else b"0 0 9 9 re f", extra))
    return pdf(lines("Antes da bomba"), b"/X Do", lines("Depois da bomba"), objects=forms)


def test_every_page_with_its_number_and_text():
    progress = []
    full = [lines(*[f"Linha {n} da folha {p}" for n in range(50)]) for p in range(1, 61)]
    document = pages.read_pdf(pdf(*full), "a.pdf", on_progress=lambda *step: progress.append(step))
    assert [page.number for page in document.pages] == list(range(1, 61))
    assert all(f"Linha 49 da folha {p.number}" in p.text for p in document.pages)
    assert {page.origin for page in document.pages} == {"texto"}
    assert (document.source, document.paged, document.warnings) == ("a.pdf", True, ())
    assert "folha 1\n" in document.text and "folha 60" in document.text
    assert progress == [(n, 60) for n in range(1, 61)]


def test_line_end_hyphen_is_joined():
    document = pages.read_pdf(
        pdf(lines("pedido por escri-", "to até o dia 10-", "20 de abril")), "a"
    )
    assert document.pages[0].text == "pedido por escrito até o dia 10-\n20 de abril"


def test_broken_page_is_reported_and_the_others_are_read():
    data = pdf(lines("Primeira"), lines("Segunda"), lines("Terceira"))
    data = data.replace(b"/Kids [5 0 R 7 0 R", b"/Kids [5 0 R 1 0 R")
    document = pages.read_pdf(data, "a.pdf")
    assert [p.origin for p in document.pages] == ["texto", "falhou", "texto"]
    assert document.pages[2].text == "Terceira"
    assert document.warnings == ("Páginas que não puderam ser lidas: 2.",)


def test_scanned_pages_are_listed_even_with_a_text_footer():
    footer = lines("Digitalizado em 10/02/2026 as 14:30 h", top=20)
    strips = b"".join(image(0, y, 595, 60) for y in range(0, 842, 60))  # digitalização em tiras
    long = lines(*["Texto de verdade nesta linha"] * 12)
    document = pages.read_pdf(
        pdf(
            lines("Primeira"),
            SCAN,
            SCAN + footer,
            image(50, 750, 80, 60) + lines("Com logotipo"),
            b"",
            strips + footer,
            SCAN + long,  # digitalização que já traz o texto reconhecido
            b"100 100 200 200 re f",  # desenho sem texto: pode ser letra em curvas
        ),
        "a.pdf",
    )
    origins = ["texto", "vazia", "texto", "texto", "vazia", "texto", "texto", "vazia"]
    assert [p.origin for p in document.pages] == origins
    assert pages.pages_to_ocr(document) == (2, 3, 6, 8)
    assert document.warnings == ("Páginas digitalizadas, ainda sem reconhecimento: 2 a 3, 6, 8.",)


def test_scan_inside_a_form_and_on_a_rotated_page():
    form = stream(
        b"q 595 0 0 842 0 0 cm /Im Do Q",
        b"/Type /XObject /Subtype /Form /BBox [0 0 595 842] "
        b"/Resources << /XObject << /Im 4 0 R >> >>",
    )
    footer = lines("Pagina 1", top=20)
    data = pdf(b"/X Do " + footer, SCAN + footer, objects=[form], page=b"/Rotate 90")
    assert pages.pages_to_ocr(pages.read_pdf(data, "a.pdf")) == (1, 2)


def test_only_scans_is_accepted_and_only_blank_is_not():
    assert pages.pages_to_ocr(pages.read_pdf(pdf(SCAN), "a.pdf")) == (1,)
    with pytest.raises(logic.SummaryError, match="em branco"):
        pages.read_pdf(pdf(b"", b" "), "a.pdf")


def test_page_limit_says_what_was_left_out():
    document = pages.read_pdf(pdf(lines("Primeira"), count=100_000), "a.pdf")
    assert len(document.pages) == pages.MAX_PAGES
    assert document.pages[0].text == "Primeira"
    assert document.warnings == (
        "O PDF passa do limite de 2.000 páginas. Ficaram de fora as páginas: 2.001 a 100.000.",
        "Páginas que não puderam ser lidas: 2 a 2.000.",
    )


def test_character_limit_never_cuts_in_silence(monkeypatch):
    data = pdf(*[lines("x" * 40)] * 5)
    monkeypatch.setattr(pages, "MAX_CHARS", 100)
    document = pages.read_pdf(data, "a.pdf")
    assert [len(p.text) for p in document.pages] == [40, 40]
    assert document.warnings == (
        "O PDF passa do limite de 100 caracteres. Ficaram de fora as páginas: 3 a 5.",
    )
    monkeypatch.setattr(pages, "MAX_CHARS", 30)
    with pytest.raises(logic.SummaryError, match="primeira página"):
        pages.read_pdf(data, "a.pdf")


def test_character_limit_survives_a_restart(monkeypatch):
    left = []

    def broken(task, on_message, cancel):
        left.append(task["chars"])
        if len(left) == 1:
            on_message("info", {"total": 3, "form": 0})
            on_message("page", (1, ("Lida", "texto", False)))
            raise pages._Broken

    monkeypatch.setattr(pages, "_run", broken)
    pages.read_pdf(b"%PDF-", "a.pdf")
    assert left == [pages.MAX_CHARS, pages.MAX_CHARS - 4]


def test_page_that_hangs_is_skipped(monkeypatch):
    monkeypatch.setattr(pages, "PAGE_SECONDS", 4)
    document = pages.read_pdf(bomb(), "a.pdf")
    assert [p.origin for p in document.pages] == ["texto", "falhou", "texto"]
    assert document.pages[2].text == "Depois da bomba"
    assert "2" in document.warnings[0]


def test_gives_up_after_too_many_hangs(monkeypatch):
    calls = []

    def broken(task, on_message, cancel):
        calls.append(task["numbers"])
        if len(calls) == 1:
            on_message("info", {"total": 9, "form": 0})
            on_message("page", (1, ("Lida", "texto")))
        raise pages._Broken

    monkeypatch.setattr(pages, "_run", broken)
    document = pages.read_pdf(b"%PDF-", "a.pdf")
    assert len(calls) == pages.MAX_BREAKS + 1
    assert [p.number for p in document.pages] == list(range(1, 10))
    assert document.warnings == ("Páginas que não puderam ser lidas: 2 a 9.",)


def test_memory_limit_ends_the_reading_with_a_message(monkeypatch):
    monkeypatch.setattr(pages, "MEMORY_LIMIT", 8 * 1024 * 1024)
    with pytest.raises(logic.SummaryError, match="memória"):
        pages.read_pdf(pdf(lines("Texto")), "a.pdf")


def test_cancel_stops_a_stuck_page():
    cancel = threading.Event()

    def progress(done, total):
        cancel.set()  # a página seguinte é a que trava

    with pytest.raises(pages.Cancelled):
        pages.read_pdf(bomb(), "a.pdf", cancel=cancel, on_progress=progress)
    with pytest.raises(pages.Cancelled):
        pages.read_pdf(bomb(), "a.pdf", cancel=cancel)


def test_refused_files(monkeypatch):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("segredo")
    locked = io.BytesIO()
    writer.write(locked)
    with pytest.raises(logic.SummaryError, match="senha"):
        pages.read_pdf(locked.getvalue(), "a.pdf")
    with pytest.raises(logic.SummaryError, match="corrompido"):
        pages.read_pdf(b"%PDF-1.4 lixo", "a.pdf")
    monkeypatch.setattr(logic, "MAX_FILE_BYTES", 10)
    with pytest.raises(logic.SummaryError, match="grande demais"):
        pages.read_pdf(b"%PDF-1.4 lixo", "a.pdf")


def test_form_is_reported():
    data = pdf(lines("Nome:")).replace(
        b"/Type /Catalog", b"/Type /Catalog /AcroForm << /Fields [5 0 R] >>"
    )
    start = data.index(b"xref")  # o texto acima mudou as posições: o leitor refaz a tabela
    document = pages.read_pdf(data[:start] + b"trailer << /Root 1 0 R >>", "a.pdf")
    assert "formulário" in document.warnings[0]


def test_scripts_of_the_pdf_cannot_run():
    from pypdfium2.version import PDFIUM_INFO

    assert not {"V8", "XFA"} & set(PDFIUM_INFO.flags)  # sem motor de JavaScript
    action = b"/Type /Catalog /OpenAction << /S /JavaScript /JS (app.alert\\(1\\)) >>"
    data = pdf(lines("Texto")).replace(b"/Type /Catalog", action)
    data = data[: data.index(b"xref")] + b"trailer << /Root 1 0 R >>"
    assert pages.read_pdf(data, "a.pdf").text == "Texto"


def test_web_page_and_text_have_no_pages():
    read = logic.extract_content("a.txt", "Olá".encode(), "text/plain")
    document = pages.from_text(read)
    assert (document.text, document.paged, document.warnings) == ("Olá", False, ())
    cut = pages.from_text(logic.Document("a.txt", "abc", truncated=True))
    assert "primeiros 3 caracteres" in cut.warnings[0]
