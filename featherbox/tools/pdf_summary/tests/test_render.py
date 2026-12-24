import io

import pytest
from PIL import Image

from .. import logic, pages
from .test_pages import SCAN, bomb, lines, pdf

TEXT = lines("O pedido deve ser feito por escri-", "to até o dia 15 de abril", "sem outra forma")


def show(data, number=1, quote="", **options):
    png, highlighted = pages.render_page(data, number, quote, **options)
    with Image.open(io.BytesIO(png), formats=["PNG"]) as image:
        return image.convert("RGB"), highlighted


def yellow(image):
    """Retângulo que contém o destaque, ou None."""
    red, _, blue = image.split()
    mask = Image.eval(blue, lambda v: 255 if v < 170 else 0)
    mask.paste(0, mask=Image.eval(red, lambda v: 255 if v < 240 else 0))
    return mask.getbbox()


def test_highlights_only_the_quote():
    data = pdf(lines("Outra"), TEXT)
    plain, highlighted = show(data, 2)
    assert plain.width in (900, 901) and not highlighted and yellow(plain) is None
    image, highlighted = show(data, 2, "até o dia 15 de abril")
    assert highlighted and image.size == plain.size
    left, top, right, bottom = yellow(image)
    scale = 900 / 595
    # A segunda linha tem a base em y=766 pontos, a partir do pé da página de 842.
    assert (842 - 766 - 12) * scale < top < bottom < (842 - 766 + 5) * scale
    assert 50 * scale < left < right < 200 * scale
    assert (
        image.crop((left, top, right, bottom)).convert("L").getextrema()[0] < 120
    )  # texto legível


@pytest.mark.parametrize(
    "quote",
    ["por escrito até o dia 15", "“feito por escrito até…”", "15 de abril sem outra forma"],
)
def test_quote_across_lines(quote):
    image, highlighted = show(pdf(TEXT), 1, quote)
    assert highlighted
    _, top, _, bottom = yellow(image)
    assert bottom - top > 14 * 900 / 595  # duas linhas


def test_rotated_and_cropped_page():
    data = pdf(TEXT, page=b"/Rotate 90 /CropBox [0 400 595 842]")
    image, highlighted = show(data, 1, "sem outra forma")
    assert highlighted
    left, top, right, bottom = yellow(image)
    scale = image.width / 442
    # Girada 90 graus, a altura no papel vira a posição horizontal, contada do corte.
    assert abs((left + right) / 2 - (752 - 400 + 4) * scale) < 8 * scale
    assert abs(top - 50 * scale) < 8 * scale and bottom > top


def test_absent_quote_and_scanned_page_have_no_highlight():
    data = pdf(TEXT, SCAN)
    for number, quote in ((1, "pago em doze parcelas"), (1, "abril"), (2, "até o dia 15 de abril")):
        image, highlighted = show(data, number, quote)
        assert not highlighted and yellow(image) is None


@pytest.mark.parametrize("number", [0, -1, 3])
def test_page_that_does_not_exist(number):
    with pytest.raises(logic.SummaryError, match="não existe"):
        pages.render_page(pdf(TEXT, TEXT), number)


def test_huge_and_thin_pages_are_limited():
    image, _ = show(pdf(TEXT, size=(14173, 14173)))
    assert image.width in (900, 901)
    image, _ = show(pdf(TEXT, size=(14173, 14173)), width=50_000)
    assert image.width * image.height < 25_100_000
    image, _ = show(pdf(TEXT, size=(3, 14000)))
    assert image.height <= 20_001


def test_page_that_hangs_becomes_an_error(monkeypatch):
    monkeypatch.setattr(pages, "PAGE_SECONDS", 3)
    with pytest.raises(logic.SummaryError, match="página 2"):
        pages.render_page(bomb(), 2)
