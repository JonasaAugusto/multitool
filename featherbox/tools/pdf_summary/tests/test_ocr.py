import importlib.util
import threading

import pytest
from PIL import Image

from featherbox_kit.ocr import layout, runner

from .. import logic, pages
from .test_pages import SCAN, bomb, lines, pdf

FOOTER = lines("Digitalizado em 10/02/2026", top=20)


def scans(count: int) -> tuple[bytes, pages.Document]:
    data = pdf(lines("Capa"), *[SCAN + FOOTER] * count)
    return data, pages.read_pdf(data, "a.pdf")


def number_of(path) -> int:
    return int(path.stem.split("-")[1])


class FakeOcr:
    """Responde com o número da página, tirado do nome do arquivo."""

    def __init__(self, cancel_at: int = 0, errors=(), silent=()):
        self.calls, self.cancel_at = [], cancel_at
        self.errors, self.silent = errors, silent
        self.sizes, self.folders = [], set()

    def __call__(self, sources, *, on_status, cancel):
        self.calls.append([number_of(source) for source in sources])
        self.folders |= {source.parent for source in sources}
        for source in sources:
            with Image.open(source) as image:
                self.sizes.append(image.size)
        assert sorted(sources[0].parent.iterdir()) == sorted(sources)
        if len(self.calls) == self.cancel_at:
            cancel.set()
            raise runner.Cancelled("Leitura cancelada.")
        on_status(runner.Status("Lendo", 0.5))
        found = []
        for number, source in zip(self.calls[-1], sources, strict=True):
            item = layout.Item(f"Texto da folha {number}", 0.99, 0, 0, 100, 10)
            page = runner.Page([] if number in self.silent else [item])
            error = "ilegível" if number in self.errors else ""
            found.append(runner.Document(source.name, [] if error else [page], error))
        return found


def test_batches_put_each_text_on_its_page(tmp_path):
    data, document = scans(25)
    progress, ocr = [], FakeOcr()
    result = pages.read_scans(
        data,
        document,
        pages.pages_to_ocr(document),
        tmp_path,
        on_progress=lambda *step: progress.append(step),
        extract=ocr,
    )
    assert ocr.calls == [list(range(2, 12)), list(range(12, 22)), list(range(22, 27))]
    assert result.pages[0] == document.pages[0]
    for page in result.pages[1:]:
        assert (page.text, page.origin) == (f"Texto da folha {page.number}", "ocr")
    assert pages.pages_to_ocr(result) == () and result.warnings == ()
    assert progress == [(5, 25), (10, 25), (15, 25), (20, 25), (22, 25), (25, 25)]
    assert ocr.sizes[0] == (1653, 2339)  # A4 a 200 dpi
    assert all(folder.parent == tmp_path for folder in ocr.folders)
    assert not list(tmp_path.iterdir())


def test_cancel_keeps_what_is_ready(tmp_path):
    data, document = scans(25)
    wanted = pages.pages_to_ocr(document)
    result = pages.read_scans(
        data, document, wanted, tmp_path, cancel=threading.Event(), extract=FakeOcr(cancel_at=2)
    )
    assert [p.number for p in result.pages if p.origin == "ocr"] == list(range(2, 12))
    assert pages.pages_to_ocr(result) == wanted[10:]
    assert result.pages[20].text == document.pages[20].text
    assert result.warnings == ("Páginas digitalizadas, ainda sem reconhecimento: 12 a 26.",)
    assert not list(tmp_path.iterdir())
    again = pages.read_scans(data, result, pages.pages_to_ocr(result), tmp_path, extract=FakeOcr())
    assert pages.pages_to_ocr(again) == () and again.warnings == ()


def test_unreadable_page_is_reported_and_the_others_go_on(tmp_path):
    data, document = scans(3)
    ocr = FakeOcr(errors=[3], silent=[4])
    result = pages.read_scans(data, document, [2, 3, 4], tmp_path, extract=ocr)
    assert [p.origin for p in result.pages] == ["texto", "ocr", "falhou", "texto"]
    assert "Digitalizado" in result.pages[2].text and "Digitalizado" in result.pages[3].text
    assert result.warnings == (
        "O reconhecimento não achou texto nestas páginas; confira: 4.",
        "Páginas que não puderam ser lidas: 3.",
    )
    assert pages.pages_to_ocr(result) == ()


def test_page_that_cannot_be_drawn_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(pages, "PAGE_SECONDS", 4)
    blank = tuple(pages.PageText(n, "", "vazia", True) for n in (1, 2, 3))
    ocr = FakeOcr()
    result = pages.read_scans(
        bomb(), pages.Document("a.pdf", blank, True), [1, 2, 3], tmp_path, extract=ocr
    )
    assert ocr.calls == [[1, 3]]
    assert [p.origin for p in result.pages] == ["ocr", "falhou", "ocr"]


def test_ocr_that_does_not_start_leaves_the_pages_pending(tmp_path):
    def broken(sources, **options):
        raise runner.OcrError("Modelos de OCR ausentes.")

    data, document = scans(2)
    result = pages.read_scans(data, document, [2, 3], tmp_path, extract=broken)
    assert pages.pages_to_ocr(result) == (2, 3)
    assert "Modelos de OCR ausentes" in result.warnings[-1]
    result = pages.read_scans(data, result, [2, 3], tmp_path, extract=FakeOcr())
    assert pages.pages_to_ocr(result) == () and result.warnings == ()


def test_page_that_breaks_the_ocr_does_not_take_the_batch(tmp_path):
    def fragile(sources, **options):
        numbers = [number_of(source) for source in sources]
        if 3 in numbers:
            raise runner.OcrError("O processo de OCR encerrou sem resposta.")
        item = layout.Item(f"Texto da folha {numbers[0]}", 0.99, 0, 0, 100, 10)
        return [runner.Document(sources[0].name, [runner.Page([item])])]

    data, document = scans(3)
    result = pages.read_scans(data, document, [2, 3, 4], tmp_path, extract=fragile)
    assert [p.origin for p in result.pages] == ["texto", "ocr", "falhou", "ocr"]


def test_character_limit_also_counts_the_ocr(tmp_path, monkeypatch):
    data, document = scans(3)
    monkeypatch.setattr(pages, "MAX_CHARS", len(document.text))
    monkeypatch.setattr(FakeOcr, "__call__", _long)
    result = pages.read_scans(data, document, [2, 3, 4], tmp_path, extract=FakeOcr())
    assert pages.pages_to_ocr(result) == (2, 3, 4)
    assert "limite de" in result.warnings[-1]


def _long(self, sources, **options):
    item = layout.Item("x" * 500, 0.99, 0, 0, 100, 10)
    return [runner.Document(source.name, [runner.Page([item])]) for source in sources]


def test_huge_page_is_reduced(tmp_path):
    data = pdf(SCAN, size=(14173, 14173))
    ocr = FakeOcr()
    pages.read_scans(data, pages.read_pdf(data, "a.pdf"), [1], tmp_path, extract=ocr)
    width, height = ocr.sizes[0]
    assert width == height and 24_000_000 < width * height < 25_100_000


def test_page_outside_the_document(tmp_path):
    data, document = scans(1)
    with pytest.raises(logic.SummaryError):
        pages.read_scans(data, document, [3], tmp_path, extract=FakeOcr())


@pytest.mark.skipif(importlib.util.find_spec("rapidocr") is None, reason="sem o pacote de OCR")
def test_real_ocr_reads_a_scanned_page(tmp_path):
    printed = pdf(lines("O prazo de entrega termina em 15 de abril", "Multa de 250 reais por dia"))
    drawn = tmp_path / "folha.pdf"
    pages._run_pages(
        printed, "draw", [1], {"folder": str(tmp_path), "dpi": 200, "pixels": 10**7}, {},
        lambda *page: None, None,
    )  # fmt: skip
    with Image.open(tmp_path / "pagina-0001.png") as image:
        image.save(drawn, "PDF", resolution=200)
    data = drawn.read_bytes()
    document = pages.read_pdf(data, "folha.pdf")
    assert pages.pages_to_ocr(document) == (1,)
    result = pages.read_scans(data, document, [1], tmp_path)
    assert result.pages[0].origin == "ocr"
    assert "15 de abril" in result.pages[0].text and "250 reais" in result.pages[0].text
