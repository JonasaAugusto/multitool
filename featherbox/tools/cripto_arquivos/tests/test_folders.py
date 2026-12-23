"""Pastas: nada falta sem aviso, nada escapa do destino e nada fica para trás em uma falha."""

import errno
import getpass
import io
import os
import tarfile

import pytest

from .. import age_format as age
from .. import folders, logic

PASSWORD = "maçã fictícia à prova"
LOG_N = 10  # rápido: a derivação da senha é testada em test_age_format
WINDOWS = os.name == "nt"


def encrypt(source, destination, **options):
    return folders.save_encrypted(source, destination, PASSWORD, log_n=LOG_N, **options)


def tar_of(path):
    with open(path, "rb") as sealed:
        reader = age.decrypting(sealed, PASSWORD)
        return b"".join(iter(lambda: reader.read(100_000), b""))


def snapshot(folder):
    """Nome, conteúdo e data de tudo o que há na pasta."""
    return {
        path.relative_to(folder).as_posix(): (
            None if path.is_dir() else path.read_bytes(),
            round(path.stat().st_mtime, 3),
        )
        for path in folder.rglob("*")
    }


@pytest.fixture
def source(tmp_path):
    """Uma pasta fictícia; no fim, o teste confere que ela não mudou."""
    folder = tmp_path / "Meus papéis"
    for name in ("vazia", "ações 2026/março"):
        (folder / name).mkdir(parents=True)
    files = {
        "a.txt": b"abc",
        "nada.txt": b"",
        "ações 2026/com espaço.bin": bytes(range(256)) * 700,
        "ações 2026/março/" + "nome comprido " * 9 + "fim.txt": b"longo",
    }
    for number, (name, content) in enumerate(files.items()):
        (folder / name).write_bytes(content)
        os.utime(folder / name, (1_600_000_000.25 + number, 1_600_000_000.25 + number))
    for name in ("ações 2026/março", "ações 2026", "vazia"):
        os.utime(folder / name, (1_500_000_000, 1_500_000_000))
    before = snapshot(folder)
    yield folder
    assert snapshot(folder) == before


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "saída"
    folder.mkdir()
    return folder


# -- criar --------------------------------------------------------------------------
def test_common_tar_opens_the_result(source, out):
    assert encrypt(source, out / "p.tar.age") == []
    with tarfile.open(fileobj=io.BytesIO(tar_of(out / "p.tar.age"))) as tar:
        members = {member.name: member for member in tar}
        assert sorted(members) == sorted(snapshot(source))
        assert tar.extractfile("ações 2026/com espaço.bin").read() == bytes(range(256)) * 700
        assert members["vazia"].isdir() and members["a.txt"].mtime == 1_600_000_000.25
    assert [p.name for p in out.iterdir()] == ["p.tar.age"]


def test_tar_does_not_carry_the_user_name(source, out):
    encrypt(source, out / "p.tar.age")
    content = tar_of(out / "p.tar.age")
    assert getpass.getuser().encode() not in content
    with tarfile.open(fileobj=io.BytesIO(content)) as tar:
        assert {(m.uid, m.gid, m.uname, m.gname) for m in tar} == {(0, 0, "", "")}


def test_empty_folder(tmp_path, out):
    (tmp_path / "vazia").mkdir()
    encrypt(tmp_path / "vazia", out / "p.tar.age")
    assert tarfile.open(fileobj=io.BytesIO(tar_of(out / "p.tar.age"))).getnames() == []


@pytest.mark.parametrize(
    ("name", "expected"), [("Fotos", "Fotos.tar.age"), ("v1.2", "v1.2.tar.age")]
)
def test_suggested_name(tmp_path, name, expected):
    assert folders.encrypted_name(tmp_path / name) == expected
    assert folders.encrypted_name(tmp_path.anchor) == "pasta.tar.age"


def link_folder(link, target):
    """Junção no Windows, que não exige permissão; link simbólico nos demais."""
    if WINDOWS:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_links_are_left_out_and_reported(tmp_path, out):
    outside, source = tmp_path / "fora", tmp_path / "pasta"
    outside.mkdir()
    source.mkdir()
    (outside / "segredo.txt").write_text("fora")
    (source / "a.txt").write_text("dentro")
    link_folder(source / "atalho", outside)
    assert encrypt(source, out / "p.tar.age") == ["atalho"]
    assert tarfile.open(fileobj=io.BytesIO(tar_of(out / "p.tar.age"))).getnames() == ["a.txt"]


def test_hard_links_enter_as_whole_files(tmp_path, out):
    source = tmp_path / "pasta"
    source.mkdir()
    (source / "a.txt").write_text("igual")
    os.link(source / "a.txt", source / "b.txt")
    encrypt(source, out / "p.tar.age")
    with tarfile.open(fileobj=io.BytesIO(tar_of(out / "p.tar.age"))) as tar:
        assert [(m.name, m.type, m.size) for m in tar] == [
            ("a.txt", tarfile.REGTYPE, 5),
            ("b.txt", tarfile.REGTYPE, 5),
        ]


def test_unreadable_file_stops_everything_and_is_named(source, out, monkeypatch):
    def refuse(path, mode="r"):
        if os.fspath(path).endswith("nada.txt"):
            raise PermissionError(errno.EACCES, "Permission denied", path)
        return open(path, mode)

    monkeypatch.setattr(folders, "open", refuse, raising=False)
    with pytest.raises(logic.CryptoFileError, match="nada.txt"):
        encrypt(source, out / "p.tar.age")
    assert not list(out.iterdir())


def test_unreadable_folder_stops_everything(source, out, monkeypatch):
    scandir = os.scandir

    def refuse(path):
        if os.fspath(path).endswith("vazia"):
            raise PermissionError(errno.EACCES, "Permission denied", path)
        return scandir(path)

    monkeypatch.setattr(folders.os, "scandir", refuse)
    with pytest.raises(logic.CryptoFileError, match="vazia"):
        encrypt(source, out / "p.tar.age")
    assert not list(out.iterdir())


def test_destination_inside_the_folder_is_refused(source):
    for folder in (source, source / "vazia"):
        with pytest.raises(logic.CryptoFileError, match="fora da pasta"):
            encrypt(source, folder / "p.tar.age")


@pytest.mark.parametrize("change", ["arquivo novo", "arquivo cresce", "arquivo some"])
def test_folder_changed_during_the_reading_is_refused(tmp_path, out, monkeypatch, change):
    source = tmp_path / "pasta"
    source.mkdir()
    for name in "abc":
        (source / name).write_bytes(b"123")
    add = folders._add

    def meddle(tar, entry):
        if entry.name == "b":
            if change == "arquivo novo":
                (source / "novo").write_bytes(b"x")
            elif change == "arquivo cresce":
                (source / "c").write_bytes(b"12345")
            else:
                (source / "c").unlink()
        add(tar, entry)

    monkeypatch.setattr(folders, "_add", meddle)
    with pytest.raises(logic.CryptoFileError, match="mudou|ler"):
        encrypt(source, out / "p.tar.age")
    assert not list(out.iterdir())


def test_too_many_items_are_refused(source, out, monkeypatch):
    monkeypatch.setattr(folders, "MAX_ITEMS", 5)
    with pytest.raises(logic.CryptoFileError, match="mais de 5 itens"):
        encrypt(source, out / "p.tar.age")
    assert not list(out.iterdir())


class StopAt(logic.Job):
    def __init__(self, stage, count):
        super().__init__()
        self.stage, self.count, self.seen = stage, count, 0

    def step(self, stage, done=0, total=0):
        self.seen += stage == self.stage
        if self.seen == self.count:
            self.cancel.set()
        super().step(stage, done, total)


@pytest.mark.parametrize(
    ("stage", "count"),
    [("Listando a pasta", 2), ("Criptografando", 4), ("Listando a pasta", 6), ("Conferindo", 2)],
)
def test_cancelling_while_encrypting_leaves_nothing(source, out, stage, count):
    with pytest.raises(logic.Cancelled):
        encrypt(source, out / "p.tar.age", job=StopAt(stage, count))
    assert not list(out.iterdir())


def test_full_disk_while_encrypting_leaves_nothing(source, out, monkeypatch):
    def full(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(age.Writer, "write", full)
    with pytest.raises(OSError) as caught:
        encrypt(source, out / "p.tar.age")
    assert caught.value.errno == errno.ENOSPC and not list(out.iterdir())
