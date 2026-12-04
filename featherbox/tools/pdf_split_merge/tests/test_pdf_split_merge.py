import asyncio
import io
import zipfile

import pytest
from pypdf import PdfReader, PdfWriter

from featherbox.tools.pdf_split_merge import logic
from featherbox.ui import dialogs


def _pdf(path, widths, password=None):
    """Cada página tem uma largura própria, para conferir a ordem."""
    writer = PdfWriter()
    for width in widths:
        writer.add_blank_page(width=width, height=300)
    if password:
        writer.encrypt(password, algorithm="AES-256")
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def _widths(data):
    return [int(page.mediabox.width) for page in PdfReader(io.BytesIO(data)).pages]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("1-3, 5", [[0, 1, 2], [4]]),
        ("4-", [[3, 4]]),
        ("-2; 3", [[0, 1], [2]]),
        (" 2 - 2 ", [[1]]),
    ],
)
def test_ranges(text, expected):
    assert logic.parse_ranges(text, 5) == expected


@pytest.mark.parametrize("text", ["", "-", "0", "6", "3-1", "a", "1--2", "1 2", "2-9"])
def test_bad_ranges(text):
    with pytest.raises(logic.PdfError):
        logic.parse_ranges(text, 5)


def test_merge_keeps_order(tmp_path):
    a = logic.inspect(_pdf(tmp_path / "a.pdf", [100, 101]))
    b = logic.inspect(_pdf(tmp_path / "b.pdf", [200]))
    before = a.path.read_bytes()
    result = logic.merge([b, a])
    assert _widths(result.data) == [200, 100, 101] and result.pages == 3
    assert a.path.read_bytes() == before
    with pytest.raises(logic.PdfError, match="dois"):
        logic.merge([a])


def test_split_modes(tmp_path):
    source = logic.inspect(_pdf(tmp_path / "doc.pdf", [101, 102, 103, 104, 105]))
    pages = logic.split(source, "paginas")
    assert pages.name == "doc-dividido.zip" and pages.files == 5
    with zipfile.ZipFile(io.BytesIO(pages.data)) as archive:
        assert archive.namelist()[0] == "1-doc-p1.pdf"
        assert _widths(archive.read("5-doc-p5.pdf")) == [105]
    extract = logic.split(source, "extrair", "5, 1-2")
    assert extract.name == "doc-extraido.pdf" and _widths(extract.data) == [105, 101, 102]
    with zipfile.ZipFile(io.BytesIO(logic.split(source, "intervalos", "1-2,1-2").data)) as z:
        assert z.namelist() == ["1-doc-p1-2.pdf", "2-doc-p1-2.pdf"]
    assert logic.split(source, "blocos", block=2).files == 3
    assert logic.split(source, "intervalos", "2-3").name == "doc-p2-3.pdf"
    with pytest.raises(logic.PdfError):
        logic.split(source, "blocos", block=0)


def test_password_and_invalid(tmp_path):
    path = _pdf(tmp_path / "s.pdf", [100, 101], password="chave")
    with pytest.raises(logic.PasswordError, match="protegido"):
        logic.inspect(path)
    with pytest.raises(logic.PasswordError, match="incorreta"):
        logic.inspect(path, "x")
    source = logic.inspect(path, "chave")
    assert "chave" not in repr(source)
    out = logic.split(source, "extrair", "2")
    assert not PdfReader(io.BytesIO(out.data)).is_encrypted and _widths(out.data) == [101]
    assert _widths(logic.merge([source, source]).data) == [100, 101, 100, 101]
    bad = tmp_path / "ruim.pdf"
    bad.write_bytes(b"%PDF-1.7 lixo")
    with pytest.raises(logic.PdfError, match="ruim.pdf"):
        logic.inspect(bad)
    with pytest.raises(logic.PdfError):
        logic.inspect(tmp_path / "sumiu.pdf")


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("pdf_split_merge")
    page = ctx.app.registry.page_class("pdf_split_merge")(ctx)
    qtbot.addWidget(page)
    bad = tmp_path / "ruim.pdf"
    bad.write_bytes(b"x")
    page.add_files([_pdf(tmp_path / "a.pdf", [100]), bad, _pdf(tmp_path / "b.pdf", [200])])
    assert page.files.count() == 2 and "ruim.pdf" in page.merge_status.text()
    page.files.item(1).setSelected(True)
    page.move_selected(-1)
    page.merge()
    wait()
    target = tmp_path / "saida" / "final.pdf"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.merge_save.save() == target and _widths(target.read_bytes()) == [200, 100]

    page.split()
    assert "Escolha um PDF" in page.split_status.text()
    page.apply_params({"modo": "dividir", "paginas": "9"})
    page.set_split_file(_pdf(tmp_path / "c.pdf", [100, 101]))
    page.split()
    wait()
    assert "fora do documento" in page.split_status.text() and not page.split_save.isEnabled()
    page.ranges.setText("2")
    page.split()
    wait()
    assert page.split_save.isEnabled() and ctx.app.trash.count_pending() == 1
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
