"""Arquivos: ida e volta e, em toda falha, destino como estava e original intacto."""

import errno
import hashlib
import os

import pytest

from .. import age_format as age
from .. import logic

PASSWORD = "maçã fictícia à prova"
LOG_N = 10  # rápido: só um teste usa o custo padrão
LARGE = bytes(range(256)) * 1000  # 256 KB: quatro blocos


def opened(path, password=PASSWORD):
    with open(path, "rb") as sealed:
        reader = age.decrypting(sealed, password)
        return b"".join(iter(lambda: reader.read(100_000), b""))


def encrypt(source, destination, password=PASSWORD, **options):
    logic.save_encrypted(source, destination, password, **{"log_n": LOG_N, **options})


@pytest.fixture
def source(tmp_path):
    """O original, numa pasta separada; no fim, o teste confere que ele não mudou."""
    folder = tmp_path / "origem"
    folder.mkdir()
    path = folder / "relatório.bin"
    path.write_bytes(LARGE)
    before = path.stat().st_mtime_ns
    yield path
    assert [p.name for p in folder.iterdir()] == [path.name]
    assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(LARGE).digest()
    assert path.stat().st_mtime_ns == before


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "saída"
    folder.mkdir()
    return folder


class Faulty:
    """Arquivo que falha com disco cheio ao passar de ``limit`` bytes ou ao esvaziar o buffer."""

    def __init__(self, raw, limit=None, flush=False):
        self.raw, self.limit, self.fail_flush = raw, limit, flush

    def write(self, data):
        if self.limit is not None and self.raw.tell() + len(data) > self.limit:
            raise OSError(errno.ENOSPC, "No space left on device")
        return self.raw.write(data)

    def flush(self):
        if self.fail_flush:
            raise OSError(errno.ENOSPC, "No space left on device")
        self.raw.flush()

    def fileno(self):
        return self.raw.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.raw.close()


def break_writes(monkeypatch, **fault):
    def fake(path, mode="r"):
        raw = open(path, mode)
        return Faulty(raw, **fault) if mode == "xb" else raw

    monkeypatch.setattr(logic, "open", fake, raising=False)


# -- cifrar -------------------------------------------------------------------------
@pytest.mark.parametrize("content", [b"", b"x", os.urandom(5 << 20)], ids=["0", "1", "5 MB"])
def test_encrypts_and_opens(tmp_path, content):
    source, target = tmp_path / "a.bin", tmp_path / "a.bin.age"
    source.write_bytes(content)
    encrypt(source, target)
    assert opened(target) == content and source.read_bytes() == content
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.bin", "a.bin.age"]


def test_default_cost_is_18(source, out):
    logic.save_encrypted(source, out / "a.age", PASSWORD)
    assert b"scrypt" in (out / "a.age").read_bytes()[:40]
    assert (out / "a.age").read_bytes().split(b"\n")[1].endswith(b" 18")


def test_suggested_name(source):
    assert logic.encrypted_name(source) == "relatório.bin.age"


@pytest.mark.parametrize(
    "fault",
    [{"limit": 10}, {"limit": 300}, {"limit": 150_000}, {"limit": len(LARGE)}, {"flush": True}],
    ids=["cabeçalho", "nonce", "meio", "bloco final", "flush"],
)
def test_full_disk_while_encrypting_leaves_nothing(source, out, monkeypatch, fault):
    break_writes(monkeypatch, **fault)
    with pytest.raises((OSError, age.AgeError)):
        encrypt(source, out / "a.age")
    assert not list(out.iterdir())


def test_failure_to_reach_the_disk_leaves_nothing(source, out, monkeypatch):
    def fail(_):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(logic.os, "fsync", fail)
    with pytest.raises(OSError):
        encrypt(source, out / "a.age")
    assert not list(out.iterdir())


@pytest.mark.parametrize("position", [60, 1000, -1], ids=["cabeçalho", "conteúdo", "final"])
def test_result_damaged_on_disk_is_not_delivered(source, out, monkeypatch, position):
    flush = logic.flush_to_disk

    def damage(file):
        flush(file)
        with open(file.name, "r+b") as other:
            data = bytearray(other.read())
            data[position] ^= 1
            other.seek(0)
            other.write(data)

    monkeypatch.setattr(logic, "flush_to_disk", damage)
    with pytest.raises(logic.CryptoFileError, match="conferência"):
        encrypt(source, out / "a.age")
    assert not list(out.iterdir())


def test_result_with_other_content_is_not_delivered(source, out, monkeypatch):
    """Autêntico, mas diferente do que foi lido."""
    monkeypatch.setattr(logic.Sink, "digest", lambda self: b"outro")
    with pytest.raises(logic.CryptoFileError, match="conferência"):
        encrypt(source, out / "a.age")
    assert not list(out.iterdir())


def test_source_changed_during_the_reading_is_refused(tmp_path, monkeypatch):
    source, target = tmp_path / "a.log", tmp_path / "a.log.age"
    source.write_bytes(LARGE)
    write = logic.Sink.write

    def grow(self, data):
        with open(source, "ab") as other:
            other.write(b"mais")
        return write(self, data)

    monkeypatch.setattr(logic.Sink, "write", grow)
    with pytest.raises(logic.CryptoFileError, match="mudou durante a leitura"):
        encrypt(source, target)
    assert [p.name for p in tmp_path.iterdir()] == ["a.log"]


def test_existing_destination_is_refused_before_the_key(source, out, monkeypatch):
    monkeypatch.setattr(age, "_wrap_key", lambda *_: pytest.fail("derivou a chave"))
    (out / "a.age").write_bytes(b"antigo")
    with pytest.raises(FileExistsError):
        encrypt(source, out / "a.age")
    with pytest.raises(logic.CryptoFileError, match="próprio original"):
        encrypt(source, source, replace=True)
    assert (out / "a.age").read_bytes() == b"antigo"


def test_replacing_keeps_the_old_file_until_the_end(source, out, monkeypatch):
    target = out / "a.age"
    target.write_bytes(b"antigo")
    with monkeypatch.context() as patch:
        break_writes(patch, limit=150_000)
        with pytest.raises(OSError):
            encrypt(source, target, replace=True)
    assert [p.name for p in out.iterdir()] == ["a.age"] and target.read_bytes() == b"antigo"
    encrypt(source, target, replace=True)
    assert opened(target) == LARGE


def test_folder_is_not_a_file(tmp_path):
    with pytest.raises(logic.CryptoFileError, match="arquivo comum"):
        encrypt(tmp_path, tmp_path / "a.age")


# -- decifrar -----------------------------------------------------------------------
@pytest.fixture
def sealed(tmp_path):
    """Um .age pronto; no fim, o teste confere que ele não mudou."""
    folder = tmp_path / "cifrado"
    folder.mkdir()
    path = folder / "foto.png.age"
    with open(path, "wb") as file, age.encrypting(file, PASSWORD, log_n=LOG_N) as writer:
        writer.write(LARGE)
    before = path.read_bytes()
    yield path
    assert [p.name for p in folder.iterdir()] == [path.name] and path.read_bytes() == before


def rewritten(tmp_path, data):
    path = tmp_path / "outro.age"
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("content", [b"", b"x", os.urandom(5 << 20)], ids=["0", "1", "5 MB"])
def test_round_trip(tmp_path, content):
    (tmp_path / "a.bin").write_bytes(content)
    encrypt(tmp_path / "a.bin", tmp_path / "a.age")
    logic.save_decrypted(tmp_path / "a.age", tmp_path / "b.bin", PASSWORD)
    assert (tmp_path / "b.bin").read_bytes() == content
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.age", "a.bin", "b.bin"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("foto.png.age", "foto.png"),
        ("FOTO.AGE", "FOTO"),
        ("foto.png", "foto-decifrado.png"),
        ("foto", "foto-decifrado"),
        ("foto..age", "foto"),
        (" .age", "decifrado"),
    ],
)
def test_suggested_name_when_decrypting(name, expected):
    assert logic.decrypted_name(name) == expected


def test_wrong_password_leaves_nothing(sealed, out):
    with pytest.raises(age.WrongPassword) as caught:
        logic.save_decrypted(sealed, out / "foto.png", "outra senha fictícia")
    assert "fictícia" not in str(caught.value) and not list(out.iterdir())


@pytest.mark.parametrize("size", [10, 170, 200, 70_000, 65_536 * 2 + 200, -1])
def test_cut_file_leaves_nothing(sealed, out, tmp_path, size):
    cut = rewritten(tmp_path, sealed.read_bytes()[:size])
    with pytest.raises(age.AgeError):
        logic.save_decrypted(cut, out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


def test_file_cut_between_blocks_leaves_nothing(sealed, out, tmp_path):
    """Todos os blocos presentes são autênticos: só falta o final."""
    data = sealed.read_bytes()
    header = data.index(b"\n", data.index(b"\n---") + 1) + 1
    cut = rewritten(tmp_path, data[: header + 16 + 2 * (65_536 + 16)])
    with pytest.raises(age.PayloadError):
        logic.save_decrypted(cut, out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


@pytest.mark.parametrize("position", [1000, 150_000, -1])
def test_altered_block_leaves_nothing(sealed, out, tmp_path, position):
    data = bytearray(sealed.read_bytes())
    data[position] ^= 1
    with pytest.raises(age.PayloadError):
        logic.save_decrypted(rewritten(tmp_path, data), out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


def test_data_after_the_end_leaves_nothing(sealed, out, tmp_path):
    longer = rewritten(tmp_path, sealed.read_bytes() + b"x")
    with pytest.raises(age.PayloadError):
        logic.save_decrypted(longer, out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


@pytest.mark.parametrize("fault", [{"limit": 10}, {"limit": 150_000}, {"flush": True}])
def test_full_disk_while_decrypting_leaves_nothing(sealed, out, monkeypatch, fault):
    break_writes(monkeypatch, **fault)
    with pytest.raises(OSError):
        logic.save_decrypted(sealed, out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


def test_decrypted_file_damaged_on_disk_is_not_delivered(sealed, out, monkeypatch):
    flush = logic.flush_to_disk

    def damage(file):
        flush(file)
        with open(file.name, "r+b") as other:
            other.write(b"!")

    monkeypatch.setattr(logic, "flush_to_disk", damage)
    with pytest.raises(logic.CryptoFileError, match="não confere"):
        logic.save_decrypted(sealed, out / "foto.png", PASSWORD)
    assert not list(out.iterdir())


def test_decrypting_does_not_overwrite(sealed, out, monkeypatch):
    monkeypatch.setattr(age, "_wrap_key", lambda *_: pytest.fail("derivou a chave"))
    (out / "foto.png").write_bytes(b"antigo")
    with pytest.raises(FileExistsError):
        logic.save_decrypted(sealed, out / "foto.png", PASSWORD)
    with pytest.raises(logic.CryptoFileError, match="próprio original"):
        logic.save_decrypted(sealed, sealed, PASSWORD, replace=True)
    assert (out / "foto.png").read_bytes() == b"antigo"


def test_high_cost_is_refused_until_accepted(sealed, out, tmp_path, monkeypatch):
    costly = rewritten(tmp_path, sealed.read_bytes().replace(b" 10\n", b" 21\n", 1))
    with pytest.raises(age.HighCost, match="2 GiB"):
        logic.save_decrypted(costly, out / "foto.png", PASSWORD)
    monkeypatch.setattr(age, "_wrap_key", lambda *_: bytes(32))  # sem gastar 2 GiB
    with pytest.raises(age.WrongPassword):
        logic.save_decrypted(costly, out / "foto.png", PASSWORD, allow_high_cost=True)
    assert not list(out.iterdir())
