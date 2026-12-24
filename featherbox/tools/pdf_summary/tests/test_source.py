import pytest

from featherbox_kit.net import Download

from .. import logic, source
from .test_pages import lines, pdf


def test_pdf_keeps_the_bytes_and_text_does_not(tmp_path):
    data = pdf(lines("Capa"), lines("Fim"))
    (tmp_path / "a.PDF").write_bytes(b"\xef\xbb\xbf" + data)
    found = source.read_path(tmp_path / "a.PDF")
    assert found.pdf == data and [page.number for page in found.document.pages] == [1, 2]
    page = Download("https://site.test/a?token=x", 200, "text/html", "", b"<p>Texto</p>")
    found = source.read_download(page)
    assert found.pdf is None and not found.document.paged
    assert (found.document.source, found.document.text) == ("https://site.test/a", "Texto")


def test_files_that_cannot_be_read(tmp_path, monkeypatch):
    with pytest.raises(logic.SummaryError, match="abrir o arquivo"):
        source.read_path(tmp_path / "nada.pdf")
    monkeypatch.setattr(logic, "MAX_FILE_BYTES", 3)
    for name, what in (("a.pdf", "PDF"), ("a.txt", "Arquivo")):
        (tmp_path / name).write_bytes(b"abcd")
        with pytest.raises(logic.SummaryError, match=f"{what} grande demais"):
            source.read_path(tmp_path / name)


def test_page_numbers():
    assert source.page_numbers("3, 10-12,11, 2 a 3,") == (2, 3, 10, 11, 12)
    for text in ("", ",", "0", "5-3", "a", "1-9999999", "1--2", "3;4", "2001"):
        with pytest.raises(logic.SummaryError):
            source.page_numbers(text)
