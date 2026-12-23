import base64
import hashlib
import io
import json
import tracemalloc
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
    stream = age._without_armor(source)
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


# -- gravação do conteúdo -----------------------------------------------------------

PASSWORD = "senha fictícia"
SEALED = age.CHUNK + 16


def encrypted(content, log_n=1):
    out = io.BytesIO()
    with age.encrypting(out, PASSWORD, log_n=log_n) as writer:
        writer.write(content)
    return out.getvalue()


def split(data):
    """Separa o arquivo em cabeçalho com nonce e blocos cifrados."""
    start = data.index(b"\n", data.index(b"\n--- ") + 1) + 1 + 16
    return data[:start], [data[at : at + SEALED] for at in range(start, len(data), SEALED)]


def content_of(chunks):
    return b"".join(bytes([65 + number]) * age.CHUNK for number in range(chunks))


@pytest.mark.parametrize("size", [0, 1, 65535, 65536, 65537, 3 * 65536])
@pytest.mark.parametrize("piece", [1 << 20, 40_000])
def test_round_trip(size, piece):
    content = (content_of(4) + b"fim")[-size:] if size else b""
    out = io.BytesIO()
    with age.encrypting(out, PASSWORD, log_n=1) as writer:
        for at in range(0, size, piece):
            writer.write(content[at : at + piece])
    _start, chunks = split(out.getvalue())
    assert len(chunks) == max(1, -(-size // age.CHUNK))
    out.seek(0)
    reader = age.decrypting(out, PASSWORD)
    assert b"".join(iter(lambda: reader.read(30_000), b"")) == content
    reader.finish()


def test_default_cost_and_fresh_secrets():
    first, second = (age.read_header(ByteReader(io.BytesIO(encrypted(b"x")))) for _ in range(2))
    assert first.stanzas[0].args[1] != second.stanzas[0].args[1]
    out = io.BytesIO()
    with age.encrypting(out, PASSWORD):
        pass
    assert header_of(out.getvalue()).stanzas[0].args[2] == b"18"


def test_wrong_password():
    with pytest.raises(WrongPassword):
        age.decrypting(io.BytesIO(encrypted(b"x")), "outra senha")


@pytest.mark.parametrize("log_n", [0, 21])
def test_writing_refuses_a_cost_that_would_not_open_everywhere(log_n):
    with pytest.raises(ValueError), age.encrypting(io.BytesIO(), PASSWORD, log_n=log_n):
        pass


def test_writing_refuses_an_empty_password():
    out = io.BytesIO()
    with pytest.raises(AgeError), age.encrypting(out, ""):
        pass
    assert out.getvalue() == b""


def test_cut_anywhere_fails():
    data = encrypted(content_of(2) + b"fim")
    start, chunks = split(data)
    edges = [len(start) - 16, len(start), len(start) + SEALED, len(start) + 2 * SEALED, len(data)]
    cuts = {edge + step for edge in edges for step in (-17, -16, -1, 0, 1, 15, 16, 17)}
    cuts |= set(range(0, len(data), 9_973))
    for cut in sorted(cut for cut in cuts if cut < len(data)):
        with pytest.raises(AgeError):
            age.decrypting(io.BytesIO(data[:cut]), PASSWORD).finish()


@pytest.mark.parametrize(
    ("order", "good"),
    [
        ([1, 0, 2], 0),  # trocados
        ([0, 2], 1),  # falta um do meio
        ([0, 0, 1, 2], 1),  # repetido
        ([0, 1, 2, 2], 2),  # final repetido: os dois são lidos como um só
        ([0, 1], 2),  # falta o final
        ([2], 0),  # só o final
    ],
)
def test_chunks_out_of_place_fail(order, good):
    content = content_of(2) + b"fim"
    start, chunks = split(encrypted(content))
    reader = age.decrypting(io.BytesIO(start + b"".join(chunks[i] for i in order)), PASSWORD)
    released, error = released_by(reader)
    assert type(error) is PayloadError
    assert released == hashlib.sha256(content[: good * age.CHUNK]).hexdigest()


def test_chunk_from_another_file_with_the_same_password_fails():
    start, chunks = split(encrypted(content_of(2)))
    _other, foreign = split(encrypted(content_of(2)))
    with pytest.raises(PayloadError):
        age.decrypting(io.BytesIO(start + chunks[0] + foreign[1]), PASSWORD).finish()


def test_any_changed_byte_fails():
    data = encrypted(b"conte\xc3\xbado")
    for at in range(len(data)):
        changed = bytearray(data)
        changed[at] ^= 1
        with pytest.raises(AgeError):
            age.decrypting(io.BytesIO(changed), PASSWORD).finish()


def test_interrupted_writing_never_looks_complete():
    out = io.BytesIO()
    with pytest.raises(KeyboardInterrupt), age.encrypting(out, PASSWORD, log_n=1) as writer:
        writer.write(content_of(2))
        raise KeyboardInterrupt
    with pytest.raises(AgeError):
        writer.write(b"x")
    with pytest.raises(PayloadError):
        age.decrypting(io.BytesIO(out.getvalue()), PASSWORD).finish()


def test_writer_stops_after_a_failed_write_even_if_the_caller_ignores_it():
    class Full(io.BytesIO):
        def write(self, data):
            if len(data) == SEALED:
                raise OSError("disco cheio")
            return super().write(data)

    out = Full()
    with pytest.raises(AgeError, match="interrompida"):
        with age.encrypting(out, PASSWORD, log_n=1) as writer:
            with pytest.raises(OSError):
                writer.write(content_of(2))
    with pytest.raises(PayloadError):
        age.decrypting(io.BytesIO(out.getvalue()), PASSWORD).finish()


def test_memory_does_not_grow_with_the_file(tmp_path):
    path = tmp_path / "grande.age"
    block = bytes(1 << 20)
    tracemalloc.start()
    try:
        with path.open("wb") as out, age.encrypting(out, PASSWORD, log_n=1) as writer:
            for _ in range(48):
                writer.write(block)
        with path.open("rb") as source:
            reader = age.decrypting(source, PASSWORD)
            total = sum(iter(lambda: len(reader.read(1 << 20)), 0))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert total == 48 << 20
    assert peak < 1 << 20


def test_secrets_stay_out_of_repr():
    out = io.BytesIO()
    with age.encrypting(out, PASSWORD, log_n=1) as writer:
        writer.write(b"texto em claro")
        shown = repr(writer)
    out.seek(0)
    reader = age.decrypting(out, PASSWORD)
    reader.read(1)
    shown += repr(reader)
    assert "texto" not in shown and "senha" not in shown
