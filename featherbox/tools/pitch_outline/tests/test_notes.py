import pytest

from .. import notes
from ..logic import InputError


@pytest.mark.parametrize(
    "data",
    [
        "ação “x”\r\nfim".encode(),
        "ação “x”\rfim".encode("cp1252"),
        b"\xef\xbb\xbf" + "ação “x”\nfim".encode(),
    ],
)
def test_encodings(data):
    assert notes.read("Notas.TXT", data) == "ação “x”\nfim"


@pytest.mark.parametrize(
    "name,data,expected",
    [
        ("a.docx", b"x", ".md ou .txt"),
        ("a.md", b"x" * (notes.MAX_BYTES + 1), "200 KB"),
        ("a.md", b"PK\0\0", "não é um texto"),
        ("a.txt", b"a\x81\xff", "não é um texto"),
    ],
)
def test_read_rejects(name, data, expected):
    with pytest.raises(InputError, match=expected):
        notes.read(name, data)
