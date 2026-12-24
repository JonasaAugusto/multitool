import getpass
import io
import re
import subprocess
import sys
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from .. import slides
from ..logic import InputError, Outline, Slide

NOW = datetime(2031, 3, 4, 15, 6, 7, 89, tzinfo=timezone(timedelta(hours=-3)))
HOSTILE = (
    "<script>alert(1)</script>",
    "[clique](javascript:alert(1))",
    "https://exemplo.com/a?b=1&c=2",
    '=HYPERLINK("http://e.com";"x")',
    "</a:t></a:r><a:hlinkClick r:id='rId9'/>",
    "file:///C:/Windows/System32/calc.exe",
)


def deck(outline):
    from pptx import Presentation

    data = slides.to_pptx(outline, now=NOW)
    return Presentation(io.BytesIO(data)), data


def one(*topics, title="Título", goal=""):
    return Outline("Capa", "", (Slide(title, goal, topics),), ())


def body(page):
    return [p.text for s in page.placeholders if s.placeholder_format.idx == 1
            for p in s.text_frame.paragraphs]  # fmt: skip


def test_deck_has_everything_in_order():
    from pptx.util import Pt

    outline = Outline(
        "Ação & <b>reação</b> 👋🏽",
        "Frase de abertura",
        (Slide("Um", "Mostrar a dor", ("é 1 < 2", "dois")), Slide("Dois", "", ())),
        ("Respire", "Sorria"),
    )
    show, _ = deck(outline)
    assert show.slide_width * 9 == show.slide_height * 16
    cover, first, second = show.slides
    assert cover.shapes.title.text == outline.title and body(cover) == ["Frase de abertura"]
    assert first.shapes.title.text == "Um" and body(first) == ["é 1 < 2", "dois"]
    assert first.notes_slide.notes_text_frame.text == "Objetivo: Mostrar a dor"
    assert second.shapes.title.text == "Dois" and len(second.placeholders) == 1
    assert second.notes_slide.notes_text_frame.text == "Dicas:\n- Respire\n- Sorria"
    assert not cover.has_notes_slide
    for paragraph in first.placeholders[1].text_frame.paragraphs:
        assert Pt(18) <= paragraph.runs[0].font.size <= Pt(28)


@pytest.mark.parametrize(
    "topics",
    [
        [f"Tópico número {n}" for n in range(14)],
        [("palavra " * 50).strip()],
        ["W" * 1500],
        ["👋🏽" * 400],
        ["curto", ("frase bem comprida. " * 60).strip(), "fim"],
    ],
)
def test_long_content_continues_without_losing_text(topics):
    show, _ = deck(one(*topics, goal="meta"))
    pages = list(show.slides)[1:]
    assert len(pages) > 1
    assert [page.shapes.title.text for page in pages] == [
        "Título",
        *["Título (continuação)"] * (len(pages) - 1),
    ]
    shown = "".join("".join(body(page)) for page in pages)
    assert re.sub(r"\s", "", shown) == re.sub(r"\s", "", "".join(topics))
    assert [page.has_notes_slide for page in pages] == [True] + [False] * (len(pages) - 1)


def test_long_titles_and_hook_are_kept_whole():
    long = "Um título que não termina nunca " * 20
    outline = Outline(long, "Gancho enorme " * 60, (Slide(long, "", ("a",)),), ())
    show, _ = deck(outline)
    cover, second, *others = show.slides
    assert cover.shapes.title.text.endswith("…") and body(second)[0].startswith(long[:300])
    everything = " ".join(" ".join(body(page)) for page in show.slides)
    assert everything.count("nunca") == 40 and everything.count("Gancho enorme") == 60
    assert all(len(page.shapes.title.text) < 200 for page in show.slides)


def test_nothing_leaves_the_slide_and_text_fits_its_box():
    from pptx.util import Pt

    outline = Outline(
        "MAIÚSCULAS LARGAS " * 30,
        "x",
        (Slide("W" * 400, "", tuple("palavra larga MW " * n for n in range(1, 40))),),
        (),
    )
    show, _ = deck(outline)
    pages = [*show.slides, show.slide_master, *show.slide_layouts]
    for shape in (shape for page in pages for shape in page.shapes):
        assert shape.left >= 0 and shape.top >= 0
        assert shape.left + shape.width <= show.slide_width
        assert shape.top + shape.height <= show.slide_height
    for shape in (shape for page in show.slides for shape in page.placeholders):
        texts = [p.text for p in shape.text_frame.paragraphs]
        size = shape.text_frame.paragraphs[0].runs[0].font.size
        box = slides._Box(0, 0, shape.width // Pt(1), shape.height // Pt(1))
        assert slides._fits(texts, size // Pt(1), box)


def test_characters_that_break_the_file_are_removed():
    show, _ = deck(one("a\x00b\x07c\ud800d\ufffee\u202ef", "\x01", "fim\tcom\u2028quebra"))
    assert body(show.slides[1]) == ["abcdef", "fim com quebra"]


def test_hostile_text_stays_text_and_the_file_needs_no_network():
    outline = Outline(HOSTILE[0], HOSTILE[1], (Slide(HOSTILE[4], HOSTILE[2], HOSTILE),), HOSTILE)
    show, data = deck(outline)
    shown = [text for page in list(show.slides)[1:] for text in body(page)]
    assert shown == list(HOSTILE) and show.slides[0].shapes.title.text == HOSTILE[0]
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        for name in package.namelist():
            assert name.endswith((".xml", ".rels")), name  # sem macro, imagem, objeto ou planilha
            content = package.read(name).decode("utf-8")
            assert "<a:hlink" not in re.sub(r"<a:hlink>.*?</a:hlink>", "", content), name
            assert "<script" not in content and "TargetMode" not in content, name
            assert "oleObj" not in content and "<p:control" not in content, name


def test_properties_are_clean():
    show, data = deck(one("x"))
    properties = show.core_properties
    assert (properties.author, properties.last_modified_by, properties.comments) == ("", "", "")
    expected = NOW.astimezone(UTC).replace(tzinfo=None, microsecond=0)
    assert properties.created == properties.modified == expected and properties.title == "Capa"
    user = getpass.getuser().lower()
    folders = {str(Path.home()).lower(), str(Path(__file__).parents[1]).lower()}
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        for name in package.namelist():
            content = package.read(name).decode("utf-8", "replace").lower()
            assert "canny" not in content and "python-pptx" not in content, name
            assert not any(folder in content for folder in folders), name
            assert not re.search(rf"\b{re.escape(user)}\b", content) or user in ("user", "root")


def test_nothing_to_export_and_too_much():
    with pytest.raises(InputError, match="nenhum slide"):
        slides.to_pptx(Outline("T", "", (), ()), now=NOW)
    with pytest.raises(InputError, match="grande demais"):
        slides.to_pptx(one("x" * 200_001), now=NOW)


def test_import_does_not_load_pptx():
    root = Path(__file__).parents[slides.__name__.count(".") + 1]
    code = f"import sys, {slides.__name__}; sys.exit('pptx' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=root, timeout=60).returncode == 0
