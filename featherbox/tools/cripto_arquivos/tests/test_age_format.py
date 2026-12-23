import base64
import io
import json
import zlib
from pathlib import Path

import pytest

from .. import age_format as age
from ..age_format import ByteReader, HeaderError, MacError

VECTORS = json.loads(Path(__file__).with_name("vetores_age.json").read_text(encoding="utf-8"))
HEADERS = ("empty", "header_", "hmac_", "stanza_", "version_")


def file_of(vector):
    data = base64.b64decode(vector["file"], validate=True)
    return zlib.decompress(data) if vector.get("compressed") else data


def named(*prefixes):
    chosen = [vector for vector in VECTORS if vector["name"].startswith(prefixes)]
    assert chosen
    return pytest.mark.parametrize("vector", chosen, ids=lambda vector: vector["name"])


def header_of(data):
    return age.read_header(ByteReader(io.BytesIO(data)))


def test_no_vector_is_missing():
    assert len({vector["name"] for vector in VECTORS}) == len(VECTORS) == 114
    for vector in VECTORS:
        assert set(vector) <= {
            *("name", "expect", "payload", "file_key", "passphrases", "armored", "compressed"),
            "file",
        }
        file_of(vector)


# -- cabeçalho ----------------------------------------------------------------------


@named(*HEADERS)
def test_header_vectors(vector):
    if vector["expect"] == "header failure":
        with pytest.raises(HeaderError):
            header_of(file_of(vector))
        return
    header = header_of(file_of(vector))
    file_key = bytes.fromhex(vector["file_key"])
    if vector["expect"] == "HMAC failure":
        with pytest.raises(MacError):
            age.check_mac(header, file_key)
    else:
        assert vector["expect"] == "success"
        age.check_mac(header, file_key)


class Endless:
    """Um arquivo que nunca acaba; conta quanto foi lido dele."""

    def __init__(self, start, repeated):
        self.start, self.repeated, self.given = start, repeated, 0

    def read(self, size):
        data = self.start or (self.repeated * (size // len(self.repeated) + 1))[:size]
        self.start = b""
        self.given += len(data)
        return data


@pytest.mark.parametrize(
    ("start", "repeated"),
    [(b"-> ", b"a"), (b"", b"-> a\n\n"), (b"-> x\n", b"a" * 64 + b"\n")],
    ids=["linha", "estrofes", "corpo"],
)
def test_huge_header_is_refused_without_reading_it_all(start, repeated):
    source = Endless(b"age-encryption.org/v1\n" + start, repeated)
    with pytest.raises(HeaderError, match="grande demais"):
        age.read_header(ByteReader(source))
    assert source.given <= 4 * age.MAX_HEADER


@pytest.mark.parametrize("size", [1, 7])
def test_source_may_return_less_than_asked(size):
    class Slow(io.BytesIO):
        def read(self, _size=-1):
            return super().read(size)

    data = file_of(next(vector for vector in VECTORS if vector["name"] == "scrypt"))
    assert age.read_header(ByteReader(Slow(data))) == header_of(data)
