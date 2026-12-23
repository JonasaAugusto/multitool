import base64
import hashlib
import io
import textwrap

import pytest

from .. import age_format as age
from ..age_format import AgeError, ByteReader, HeaderError, NotPassword, PayloadError
from ..armor import ArmorError, ArmorReader
from .test_age_format import (
    PASSWORD,
    Endless,
    content_of,
    encrypted,
    file_of,
    named,
    open_with_file_key,
    released_by,
)

BEGIN = "-----BEGIN AGE ENCRYPTED FILE-----"
END = "-----END AGE ENCRYPTED FILE-----"


def armored(data, eol="\n"):
    lines = textwrap.wrap(base64.b64encode(data).decode(), 64)
    return eol.join([BEGIN, *lines, END, ""]).encode()


@named("armor_")
def test_armor_vectors(vector):
    assert vector["armored"]
    source = io.BytesIO(file_of(vector))
    if vector["expect"] == "armor failure":
        armor = ArmorReader(ByteReader(source))
        with pytest.raises(ArmorError):
            while armor.read():
                pass
        source.seek(0)
        with pytest.raises(AgeError):
            open_with_file_key(source, vector["file_key"]).finish()
    elif vector["expect"] == "header failure":
        with pytest.raises(HeaderError):
            open_with_file_key(source, vector["file_key"])
    elif vector["expect"] == "no match":
        with pytest.raises(NotPassword):
            age.decrypting(source, PASSWORD)
    else:
        if "passphrases" in vector:
            reader = age.decrypting(source, vector["passphrases"][0])
        else:
            reader = open_with_file_key(source, vector["file_key"])
        released, error = released_by(reader)
        assert released == vector["payload"]
        assert (
            type(error)
            is {"success": type(None), "payload failure": PayloadError}[vector["expect"]]
        )


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
@pytest.mark.parametrize("content", [b"", b"x", content_of(2) + b"fim"], ids=len)
def test_binary_and_armored_open_the_same_way(content, eol):
    data = encrypted(content)
    for stored in (data, armored(data, eol)):
        reader = age.decrypting(io.BytesIO(stored), PASSWORD)
        assert released_by(reader) == (hashlib.sha256(content).hexdigest(), None)


def test_last_chunk_waits_for_the_end_of_the_armor():
    data = armored(encrypted(b"texto")).replace(END.encode(), b"")
    reader = age.decrypting(io.BytesIO(data), PASSWORD)
    for _ in range(2):
        with pytest.raises(ArmorError):
            reader.read(10)


@pytest.mark.parametrize(
    ("start", "repeated"),
    [("", b"\n"), ("", b" "), (BEGIN, b"A"), (f"{BEGIN}\n{END}\n", b"\n")],
    ids=["linhas antes", "espaços antes", "linha sem fim", "espaço depois"],
)
def test_endless_text_is_refused(start, repeated):
    source = Endless(start.encode(), repeated)
    with pytest.raises(AgeError):
        age.decrypting(source, PASSWORD)
    assert source.given <= 2 * age.CHUNK
