"""Conversões reais de imagem e documento, com arquivos gerados no próprio teste."""

import multiprocessing
import os
import queue
import signal
import threading
import time
import zipfile
from pathlib import Path

import pytest

from .. import formats, logic

MARKDOWN = """# Relatório de ações

Texto com **negrito**, *itálico*, `código` e [um link](https://example.com/a).

- primeiro item
- segundo item
  - subitem

1. um
2. dois

> citação

```
x = 1 < 2 & "a"
```

| Nome | Preço |
|------|-------|
| Pão  | R$ 1,50 |

<b>marcação crua</b> e <img src="http://127.0.0.1:9/x.png">
"""


def run(tmp_path, sources, target, **options):
    workdir = tmp_path / f"trabalho-{len(list(tmp_path.iterdir()))}"
    workdir.mkdir()
    return logic.run(logic.Job(tuple(sources), target, **options), workdir)


def image(path: Path, size=(640, 480), mode="RGB", fmt=None, noisy=False):
    from PIL import Image

    if noisy:
        picture = Image.effect_noise(size, 60).convert(mode)
    else:
        picture = Image.new(mode, size, (200, 30, 30, 120)[: len(mode)] if mode != "L" else 90)
    picture.save(path, fmt)
    return path


def sleeping_worker(messages, task):
    time.sleep(60)


def dying_worker(messages, task):
    os._exit(7)


# -- formatos ------------------------------------------------------------------
@pytest.mark.parametrize(
    "term,expected",
    [
        ("Foto", "imagem"),
        ("áudio", "audio"),
        (".JPEG", "jpg"),
        ("Word", "docx"),
        ("mp4", "mp4"),
        ("PDF", "pdf"),
        ("planilha", ""),
        (None, ""),
        (3, ""),
    ],
)
def test_normalize_term(term, expected):
    assert formats.normalize_term(term) == expected


def test_targets():
    assert "pdf" in formats.targets_for("jpg")
    assert "mp3" in formats.targets_for("mp4")
    assert "mp3" not in formats.targets_for("mp3")
    assert formats.targets_for("wav", "compactar")[0] == "mp3"
    assert formats.targets_for("png", "compactar")[0] == "png"
    assert formats.targets_for("txt", "compactar") == ("zip",)
    assert formats.targets_for("exe") == ()
    assert "pdf" in formats.common_targets(["jpg", "png"], "converter")
    assert "png" in formats.common_targets(["jpg", "png"], "converter")
    assert "jpg" not in formats.common_targets(["jpg", "jpg"], "converter")
    assert formats.common_targets(["mp3", "docx"], "converter") == ()


def test_validation_errors(tmp_path):
    empty = tmp_path / "v.txt"
    empty.touch()
    other = tmp_path / "x.exe"
    other.write_bytes(b"1")
    good = tmp_path / "a.txt"
    good.write_text("oi")
    for sources, target in (
        ([], "pdf"),
        ([empty], "pdf"),
        ([other], "pdf"),
        ([good], "mp3"),
        ([tmp_path / "nao.txt"], "pdf"),
    ):
        with pytest.raises(logic.ConversionError):
            logic.validate(logic.Job(tuple(sources), target))
    with pytest.raises(logic.ConversionError):
        logic.validate(logic.Job((good,), "pdf", quality="ótima"))


# -- imagens e PDF --------------------------------------------------------------
@pytest.mark.parametrize("target", ["jpg", "webp", "bmp", "tiff", "gif", "ico"])
def test_image_formats(tmp_path, target):
    from PIL import Image

    source = image(tmp_path / "foto.png", mode="RGBA")
    outcome = run(tmp_path, [source], target)
    assert outcome.name == f"foto.{target}"
    with Image.open(outcome.path) as result:
        assert result.format.lower() == {"jpg": "jpeg"}.get(target, target)
    assert source.is_file()


def test_photo_to_pdf_and_merge(tmp_path):
    from pypdf import PdfReader

    first = image(tmp_path / "a.jpg")
    second = image(tmp_path / "b.png", (300, 900), "RGBA")
    single = run(tmp_path, [first], "pdf")
    assert len(PdfReader(single.path).pages) == 1
    merged = run(tmp_path, [first, second], "pdf")
    pages = PdfReader(merged.path).pages
    assert len(pages) == 2 and merged.name == "a-e-mais-1.pdf"
    assert max(float(v) for v in pages[1].mediabox[2:]) == pytest.approx(842, abs=3)  # A4
    separate = run(tmp_path, [first, second], "pdf", merge=False)
    assert sorted(zipfile.ZipFile(separate.path).namelist()) == ["a.pdf", "b.pdf"]


def test_multipage_tiff_to_pdf(tmp_path):
    from PIL import Image
    from pypdf import PdfReader

    pages = [Image.new("RGB", (300, 400), color) for color in ("white", "gray", "black")]
    source = tmp_path / "scan.tiff"
    pages[0].save(source, save_all=True, append_images=pages[1:])
    assert len(PdfReader(run(tmp_path, [source], "pdf").path).pages) == 3


def test_pdf_to_images(tmp_path):
    from PIL import Image

    pdf = run(tmp_path, [image(tmp_path / "a.jpg"), image(tmp_path / "b.jpg")], "pdf").path
    outcome = run(tmp_path, [pdf], "png")
    assert outcome.name.endswith(".zip")
    assert zipfile.ZipFile(outcome.path).namelist() == ["pagina-1.png", "pagina-2.png"]
    one = run(tmp_path, [run(tmp_path, [tmp_path / "a.jpg"], "pdf").path], "jpg")
    assert Image.open(one.path).format == "JPEG"


def test_compress_image_and_pdf(tmp_path):
    from PIL import Image
    from pypdf import PdfReader

    source = image(tmp_path / "ruido.jpg", (1600, 1200), noisy=True)
    smaller = run(tmp_path, [source], "jpg", mode="compactar", quality="baixa", max_side=800)
    assert smaller.after < smaller.before and smaller.name == "ruido-compactado.jpg"
    assert max(Image.open(smaller.path).size) == 800

    pdf = run(tmp_path, [source], "pdf", quality="alta").path
    packed = run(tmp_path, [pdf], "pdf", mode="compactar", quality="baixa")
    assert packed.after < packed.before * 0.7
    assert len(PdfReader(packed.path).pages) == 1


def test_compress_without_gain_is_refused(tmp_path):
    tiny = tmp_path / "t.txt"
    tiny.write_text("a")
    with pytest.raises(logic.ConversionError, match="Não houve ganho"):
        run(tmp_path, [tiny], "zip", mode="compactar")


def test_batch_keeps_files_that_do_not_shrink(tmp_path):
    big = image(tmp_path / "grande.png", (900, 900), noisy=True)
    from PIL import Image

    small = tmp_path / "pequena.jpg"
    Image.effect_noise((600, 600), 60).convert("RGB").save(small, quality=10)
    outcome = run(tmp_path, [big, small], "jpg", mode="compactar", quality="alta")
    assert "pequena.jpg" in zipfile.ZipFile(outcome.path).namelist()
    assert any("pequena.jpg" in note for note in outcome.notes)
    assert big.is_file() and small.is_file()


def test_corrupted_inputs(tmp_path):
    for name, target in (("x.jpg", "png"), ("x.pdf", "txt"), ("x.docx", "md"), ("y.pdf", "pdf")):
        broken = tmp_path / name
        broken.write_bytes(b"isto nao e o formato" * 20)
        mode = "compactar" if name == "y.pdf" else "converter"
        with pytest.raises(logic.ConversionError):
            run(tmp_path, [broken], target, mode=mode)


# -- documentos -----------------------------------------------------------------
def test_markdown_to_docx_to_markdown_and_text(tmp_path):
    import docx

    source = tmp_path / "relatório.md"
    source.write_text(MARKDOWN, "utf-8")
    word = run(tmp_path, [source], "docx")
    document = docx.Document(str(word.path))
    styles = [p.style.name for p in document.paragraphs]
    assert "Heading 1" in styles and "List Bullet" in styles and "List Number" in styles
    assert document.tables[0].cell(1, 0).text == "Pão"

    renamed = tmp_path / "volta.docx"
    renamed.write_bytes(word.path.read_bytes())
    back = run(tmp_path, [renamed], "md").path.read_text("utf-8")
    assert "# Relatório de ações" in back
    assert "**negrito**" in back and "*itálico*" in back
    assert "- primeiro item\n- segundo item\n   - subitem" in back
    assert "1. um\n2. dois" in back
    assert "| Pão | R$ 1,50 |" in back
    plain = run(tmp_path, [renamed], "txt").path.read_text("utf-8")
    assert "Relatório de ações" in plain and "**" not in plain


def test_markdown_to_pdf_to_text(tmp_path):
    source = tmp_path / "doc.md"
    source.write_text(MARKDOWN, "utf-8")
    pdf = run(tmp_path, [source], "pdf").path
    assert pdf.read_bytes().startswith(b"%PDF")
    text = run(tmp_path, [pdf], "txt").path.read_text("utf-8")
    assert "Relatório de ações" in text and "R$ 1,50" in text
    assert "<b>marcação crua</b>" in text  # escapado, não interpretado
    assert run(tmp_path, [pdf], "docx").after > 0


def test_text_encodings_and_special_characters(tmp_path):
    source = tmp_path / "antigo.txt"
    source.write_bytes("Ação número 1\x0c\x01\r\n\r\n# não é título <x>".encode("cp1252"))
    word = run(tmp_path, [source], "docx")
    renamed = tmp_path / "w.docx"
    renamed.write_bytes(word.path.read_bytes())
    markdown = run(tmp_path, [renamed], "md").path.read_text("utf-8")
    assert "Ação número 1" in markdown and r"\# não é título \<x>" in markdown
    assert run(tmp_path, [source], "pdf").after > 0
    binary = tmp_path / "bin.txt"
    binary.write_bytes(b"\x00\x01\x02")
    with pytest.raises(logic.ConversionError, match="texto"):
        run(tmp_path, [binary], "pdf")


def test_pdf_without_text(tmp_path):
    pdf = run(tmp_path, [image(tmp_path / "a.jpg")], "pdf").path
    with pytest.raises(logic.ConversionError, match="OCR"):
        run(tmp_path, [pdf], "txt")


def test_compress_docx(tmp_path):
    import docx

    picture = image(tmp_path / "p.jpg", (2400, 1800), noisy=True)
    document = docx.Document()
    document.add_paragraph("com imagem")
    document.add_picture(str(picture))
    source = tmp_path / "pesado.docx"
    document.save(str(source))
    outcome = run(tmp_path, [source], "docx", mode="compactar", quality="baixa")
    assert outcome.after < outcome.before * 0.6
    assert docx.Document(str(outcome.path)).paragraphs[0].text == "com imagem"


def test_cancel(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job((image(tmp_path / "a.png"),), "jpg"), tmp_path / "w", cancel=cancel)


def test_cancel_in_the_middle_ends_the_process(tmp_path, monkeypatch):
    source = tmp_path / "a.txt"
    source.write_text("texto", "utf-8")
    cancel = threading.Event()
    monkeypatch.setattr(logic.worker, "run", sleeping_worker)
    threading.Timer(1, cancel.set).start()
    with pytest.raises(logic.Cancelled, match="^Conversão cancelada.$"):
        logic.run(logic.Job((source,), "pdf"), tmp_path / "w", cancel=cancel)
    assert not multiprocessing.active_children()


def test_process_that_dies_is_explained(tmp_path, monkeypatch):
    source = tmp_path / "a.txt"
    source.write_text("texto", "utf-8")
    monkeypatch.setattr(logic.worker, "run", dying_worker)
    with pytest.raises(logic.ConversionError, match=r"processo de conversão .*\(código 7\)"):
        logic.run(logic.Job((source,), "pdf"), tmp_path / "w")


def test_worker_leaves_ctrl_c_to_the_main_program(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("texto", "utf-8")
    task = {"sources": [str(source)], "destination": str(tmp_path / "s.md"), "target": "md"}
    task |= {"mode": "converter", "quality": "media", "max_side": 0}
    messages = queue.Queue()
    before = signal.getsignal(signal.SIGINT)
    try:
        logic.worker.run(messages, task)
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGINT, before)
    assert messages.get_nowait() == ("done", str(tmp_path / "s.md"))


# AES-256 depende do pacote cryptography, que o pypdf não instala sozinho.
@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_encrypted_pdf(tmp_path, algorithm):
    from pypdf import PdfWriter

    for name, password in (("aberto", ""), ("fechado", "segredo")):
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.encrypt(password, owner_password="dono", algorithm=algorithm)
        source = tmp_path / f"{name}.pdf"
        writer.write(source)
        with pytest.raises(logic.ConversionError, match="protegido por senha"):
            run(tmp_path, [source], "pdf", mode="compactar")
    with pytest.raises(logic.ConversionError, match="protegido por senha"):
        run(tmp_path, [tmp_path / "fechado.pdf"], "png")
    assert run(tmp_path, [tmp_path / "aberto.pdf"], "png").path.stat().st_size > 0


def test_docx_that_expands_too_much_is_refused(tmp_path, monkeypatch):
    from .. import documents

    source = tmp_path / "a.docx"
    documents.write([documents.Block("paragraph", [documents.Run("a" * 50_000)])], source, "docx")
    assert documents.read(source)
    monkeypatch.setattr(documents, "MAX_DOCX_TEXT", source.stat().st_size + 20_000)
    with pytest.raises(logic.ConversionError, match="grande demais"):
        documents.read(source)


def test_docx_with_an_impossible_table_is_refused(tmp_path):
    import docx

    from .. import documents

    source, document = tmp_path / "a.docx", docx.Document()
    cell = document.add_table(1, 1).rows[0].cells[0]
    cell.text = "olá"
    for columns, fits in ((3, True), (2000, False)):
        cell._tc.grid_span = columns
        document.save(source)
        if fits:
            assert len(documents.read(source)[0].rows[0]) == columns
        else:
            with pytest.raises(logic.ConversionError, match="colunas"):
                documents.read(source)
