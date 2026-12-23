import base64
import hashlib
import io
import json
import zlib
from pathlib import Path

import pytest

from .. import age_format as age
from ..age_format import (
    AgeError,
    ByteReader,
    HeaderError,
    HighCost,
    MacError,
    NotPassword,
    PayloadError,
    WrongPassword,
)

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


def open_with_file_key(source, file_key):
    """Abre os vetores cifrados para chave pública, que a ferramenta não aceita."""
    stream = ByteReader(source)
    header = age.read_header(stream)
    return age._reader(header, stream, bytes.fromhex(file_key))


def released_by(reader):
    """Tudo o que saiu do leitor e o erro que o parou, se houve."""
    released = hashlib.sha256()
    try:
        while data := reader.read(50_000):
            released.update(data)
    except AgeError as error:
        return released.hexdigest(), error
    return released.hexdigest(), None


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


# -- senha --------------------------------------------------------------------------


def scrypt_header(log_n, body=bytes(32)):
    return age.Header((age.Stanza((b"scrypt", b"A" * 22, log_n), body),), b"", b"")


@pytest.fixture
def no_scrypt(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("não era para calcular o scrypt")

    monkeypatch.setattr(age, "Scrypt", forbidden)


@named("scrypt")
def test_scrypt_vectors(vector):
    def unwrap():
        return age.unwrap(header_of(file_of(vector)), vector["passphrases"][0])

    if vector["expect"] == "success":
        assert unwrap() == bytes.fromhex(vector["file_key"])
        return
    unknown = vector["name"] == "scrypt_uppercase"  # "Scrypt" é outro tipo de estrofe
    no_match = NotPassword if unknown else WrongPassword
    with pytest.raises({"no match": no_match, "header failure": HeaderError}[vector["expect"]]):
        unwrap()


@named("scrypt")
def test_invalid_headers_are_refused_before_scrypt(vector, no_scrypt):
    if vector["expect"] == "header failure":
        with pytest.raises(HeaderError):
            age.unwrap(header_of(file_of(vector)), "password", allow_high_cost=True)


@pytest.mark.parametrize("log_n", [b"23", b"99", b"100", b"9" * 5000])
def test_absurd_cost_is_refused_even_when_allowed(log_n, no_scrypt):
    with pytest.raises(HeaderError, match="4 GiB"):
        age.unwrap(scrypt_header(log_n), "senha fictícia", allow_high_cost=True)


@pytest.mark.parametrize(("log_n", "memory"), [(21, "2 GiB"), (22, "4 GiB")])
def test_high_cost_asks_first(log_n, memory, no_scrypt):
    with pytest.raises(HighCost, match=memory) as error:
        age.unwrap(scrypt_header(b"%d" % log_n), "senha fictícia")
    assert error.value.log_n == log_n


@pytest.mark.parametrize(("log_n", "allow"), [(20, False), (21, True), (22, True)])
def test_accepted_cost_reaches_scrypt_and_lack_of_memory_is_explained(monkeypatch, log_n, allow):
    asked = []

    def no_memory(**kwargs):
        asked.append(kwargs["n"])
        raise MemoryError

    monkeypatch.setattr(age, "Scrypt", no_memory)
    with pytest.raises(AgeError, match="Falta memória.* GiB"):
        age.unwrap(scrypt_header(b"%d" % log_n), "senha fictícia", allow_high_cost=allow)
    assert asked == [2**log_n]


def test_errors_never_carry_the_password():
    password = "segredo-fictício"
    for typed in (password, password + "\ud800"):
        with pytest.raises(AgeError) as caught:
            age.unwrap(scrypt_header(b"1"), typed)
        error = caught.value
        while error is not None:
            assert "segredo" not in f"{error} {error!r} {error.args}"
            error = error.__cause__ or error.__context__


# -- leitura do conteúdo ------------------------------------------------------------


@named("stream_")
def test_stream_vectors(vector):
    source = io.BytesIO(file_of(vector))
    if vector["expect"] == "header failure":
        with pytest.raises(HeaderError):
            open_with_file_key(source, vector["file_key"])
        return
    reader = open_with_file_key(source, vector["file_key"])
    released, error = released_by(reader)
    assert released == vector["payload"]
    if vector["expect"] == "success":
        assert error is None
        return
    assert vector["expect"] == "payload failure"
    assert type(error) is PayloadError
    with pytest.raises(PayloadError):  # insistir não faz o arquivo passar por inteiro
        reader.finish()


@named(*HEADERS, "scrypt")
def test_whole_file_vectors(vector):
    def opened():
        source = io.BytesIO(file_of(vector))
        if "passphrases" in vector:
            return age.decrypting(source, vector["passphrases"][0])
        return open_with_file_key(source, vector["file_key"])

    if vector["expect"] == "success":
        assert released_by(opened()) == (vector["payload"], None)
    else:
        with pytest.raises(AgeError):
            opened()


@named("stanza_empty_body", "stream_two_chunks")
def test_file_for_a_key_is_explained(vector):
    with pytest.raises(NotPassword, match="chave"):
        age.decrypting(io.BytesIO(file_of(vector)), "senha fictícia")
