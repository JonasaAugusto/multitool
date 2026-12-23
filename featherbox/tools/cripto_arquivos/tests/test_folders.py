"""Pastas: nada falta sem aviso, nada escapa do destino e nada fica para trás em uma falha."""

import errno
import getpass
import io
import os
import subprocess
import sys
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


# -- extrair ------------------------------------------------------------------------
def member(name, content=b"", **fields):
    info = tarfile.TarInfo(name)
    info.size = len(content)
    for field, value in fields.items():
        setattr(info, field, value)
    return info, content


def tar_with(*members, close=True):
    out = io.BytesIO()
    tar = tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT)
    for info, content in members:
        out.write(info.tobuf(tarfile.PAX_FORMAT) + content + bytes(-len(content) % 512))
    if close:
        out.write(bytes(1024))
    assert tar
    return out.getvalue()


def sealed_with(tmp_path, content):
    path = tmp_path / "recebido.tar.age"
    with open(path, "wb") as file, age.encrypting(file, PASSWORD, log_n=LOG_N) as writer:
        writer.write(content)
    return path


def extract(path, out, **options):
    folders.save_decrypted(path, out / "pasta", PASSWORD, **options)


def everything(tmp_path):
    return sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))


def test_round_trip_keeps_names_contents_and_dates(source, out):
    encrypt(source, out / "p.tar.age")
    extract(out / "p.tar.age", out)
    assert snapshot(out / "pasta") == snapshot(source)
    assert sorted(p.name for p in out.iterdir()) == ["p.tar.age", "pasta"]


def test_empty_folder_round_trip(tmp_path, out):
    (tmp_path / "vazia").mkdir()
    encrypt(tmp_path / "vazia", out / "p.tar.age")
    extract(out / "p.tar.age", out)
    assert list((out / "pasta").iterdir()) == []


@pytest.mark.parametrize("format", [tarfile.GNU_FORMAT, tarfile.PAX_FORMAT])
def test_tar_from_other_programs(source, out, tmp_path, format):
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w", format=format) as tar:
        tar.add(source, arcname=".")
    extract(sealed_with(tmp_path, content.getvalue()), out)
    names = {name: data for name, (data, _) in snapshot(out / "pasta").items()}
    assert names == {name: data for name, (data, _) in snapshot(source).items()}


HOSTILE = {
    "sobe": member("../x", b"1"),
    "sobe no meio": member("a/../../x", b"1"),
    "sobe com barra invertida": member("..\\x", b"1"),
    "unidade": member("C:/x", b"1"),
    "unidade relativa": member("C:x", b"1"),
    "absoluto": member("/x", b"1"),
    "rede": member("//servidor/x", b"1"),
    "caminho estendido": member("\\\\?\\C:\\x", b"1"),
    "fluxo alternativo": member("a.txt:oculto", b"1"),
    "reservado": member("CON", b"1"),
    "reservado com extensão": member("sub/nul.txt", b"1"),
    "reservado com espaço": member("Com1 .txt", b"1"),
    "reservado com expoente": member("LPT¹", b"1"),
    "reservado como pasta": member("aux/x", b"1"),
    "ponto final": member("a.", b"1"),
    "espaço final": member("a /b", b"1"),
    "caractere de controle": member("a\nb", b"1"),
    "curinga": member("a*", b"1"),
    "nome vazio no meio": member("a//b", b"1"),
    "nome longo demais": member("a" * 256, b"1"),
    "fundo demais": member("/".join("a" * 101), b"1"),
    "link simbólico": member("x", type=tarfile.SYMTYPE, linkname="../../fora"),
    "link para dentro": member("x", type=tarfile.SYMTYPE, linkname="antes.txt"),
    "hard link": member("x", type=tarfile.LNKTYPE, linkname="antes.txt"),
    "esparso": member("x", type=tarfile.GNUTYPE_SPARSE),
    "esparso em PAX": member("x", pax_headers={"GNU.sparse.map": "0,1", "GNU.sparse.size": "9"}),
    "esparso só com tamanho": member("x", pax_headers={"GNU.sparse.realsize": "999999999999"}),
    "dispositivo": member("x", type=tarfile.CHRTYPE),
    "fila": member("x", type=tarfile.FIFOTYPE),
    "tipo desconhecido": member("x", type=b"Z"),
    "tamanho maior que o arquivo": member("x", pax_headers={"size": "99999999999999"}),
    "tamanho negativo": member("x", pax_headers={"size": "-512"}),
    "só muda em maiúsculas": member("ANTES.txt", b"1"),
    "pasta que só muda em maiúsculas": member("Sub/x", b"1"),
    "repetido": member("antes.txt", b"1"),
    "arquivo usado como pasta": member("antes.txt/x", b"1"),
    "pasta com nome de arquivo": member("antes.txt", type=tarfile.DIRTYPE),
    "arquivo com nome de pasta": member("sub", b"1"),
}


@pytest.mark.parametrize("hostile", HOSTILE.values(), ids=HOSTILE)
def test_hostile_tar_is_refused_and_leaves_nothing(tmp_path, out, hostile):
    good = member("antes.txt", b"bom"), member("sub/bom.txt", b"bom")
    path = sealed_with(tmp_path, tar_with(*good, hostile))
    before = everything(tmp_path)
    with pytest.raises(logic.CryptoFileError) as caught:
        extract(path, out)
    assert "extraído" in str(caught.value) and str(caught.value).isprintable()
    assert everything(tmp_path) == before


def test_names_that_only_look_alike_are_accepted(tmp_path, out):
    names = ["Masse", "Maße", "console.txt", "com10", ".oculto", "a..b", "nulo"]
    extract(sealed_with(tmp_path, tar_with(*(member(name, b"1") for name in names))), out)
    assert sorted(p.name for p in (out / "pasta").iterdir()) == sorted(names)


GOOD = tar_with(member("a.txt", b"abc" * 1000))
BROKEN = {
    "não é tar": b"texto comum " * 100,
    "vazio": b"",
    "tar cortado no conteúdo": GOOD[:1500],
    "tar sem o final": tar_with(member("a.txt", b"abc"), close=False),
    "cabeçalho estragado no meio": tar_with(member("a", b"1"), close=False) + b"lixo" * 256,
    "outro tar depois do fim": GOOD + GOOD,
    "dado escondido muito depois do fim": GOOD + bytes(200_000) + b"x",
    "cabeçalhos aninhados": tarfile.TarInfo.create_pax_global_header({"a": "b"}) * 900 + GOOD,
    "cabeçalho enorme": tarfile.TarInfo.create_pax_global_header({"a": "b" * 3_000_000}) + GOOD,
}


@pytest.mark.parametrize("content", BROKEN.values(), ids=BROKEN)
def test_broken_tar_is_refused_and_leaves_nothing(tmp_path, out, content):
    path = sealed_with(tmp_path, content)
    with pytest.raises(folders.UnsafeFolder):
        extract(path, out)
    assert not list(out.iterdir())


def test_file_cut_after_the_end_of_the_tar_is_refused(tmp_path, out):
    """O tarfile já parou de ler: só ``finish()`` percebe que falta o bloco final."""
    path = sealed_with(tmp_path, GOOD + bytes(200_000))
    path.write_bytes(path.read_bytes()[:-1000])
    with pytest.raises(age.PayloadError):
        extract(path, out)
    assert not list(out.iterdir())


def test_wrong_password_leaves_nothing(tmp_path, out):
    with pytest.raises(age.WrongPassword):
        folders.save_decrypted(sealed_with(tmp_path, GOOD), out / "pasta", "outra senha fictícia")
    assert not list(out.iterdir())


def test_too_many_items_leave_nothing(tmp_path, out, monkeypatch):
    monkeypatch.setattr(folders, "MAX_ITEMS", 5)
    path = sealed_with(tmp_path, tar_with(member("a/b/c/d/e/f", b"1")))
    with pytest.raises(logic.CryptoFileError, match="mais de 5 itens"):
        extract(path, out)
    assert not list(out.iterdir())


def test_existing_destination_is_never_touched(tmp_path, out, monkeypatch):
    monkeypatch.setattr(age, "_wrap_key", lambda *_: pytest.fail("derivou a chave"))
    (tmp_path / "x.age").write_bytes(b"x")
    (out / "pasta").mkdir()
    with pytest.raises(logic.CryptoFileError, match="já existe"):
        extract(tmp_path / "x.age", out)
    assert list(out.iterdir()) == [out / "pasta"]


def test_destination_created_during_the_work_is_kept(tmp_path, out):
    class Meddler(logic.Job):
        def step(self, *args):
            (out / "pasta").mkdir(exist_ok=True)

    with pytest.raises(logic.CryptoFileError, match="já existe"):
        extract(sealed_with(tmp_path, GOOD), out, job=Meddler())
    assert list(out.iterdir()) == [out / "pasta"] and not list((out / "pasta").iterdir())


@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_cancelling_while_extracting_leaves_nothing(tmp_path, out, count):
    path = sealed_with(tmp_path, tar_with(member("a", b"1" * 100_000), member("b/c", b"2")))
    with pytest.raises(logic.Cancelled):
        extract(path, out, job=StopAt("Descriptografando", count))
    assert not list(out.iterdir())


@pytest.mark.parametrize("step", ["mkdir", "gravar", "fsync", "rename"])
def test_failure_while_extracting_leaves_nothing(tmp_path, out, monkeypatch, step):
    path = sealed_with(tmp_path, tar_with(member("a", b"1"), member("b/c", b"2")))
    full = OSError(errno.ENOSPC, "No space left on device")
    calls = []

    def fail_second(original):
        def fake(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise full
            return original(*args, **kwargs)

        return fake

    if step == "mkdir":
        monkeypatch.setattr(folders.Path, "mkdir", fail_second(folders.Path.mkdir))
    elif step == "gravar":
        monkeypatch.setattr(logic, "open", fail_second(open), raising=False)
    elif step == "fsync":
        monkeypatch.setattr(logic.os, "fsync", fail_second(os.fsync))
    else:
        calls.append(1)
        monkeypatch.setattr(folders.os, "rename", fail_second(os.rename))
    with pytest.raises(OSError) as caught:
        extract(path, out)
    assert caught.value is full and len(calls) == 2
    assert not list(out.iterdir())


def test_partial_folder_that_cannot_be_removed_is_reported(tmp_path, out, monkeypatch):
    monkeypatch.setattr(folders.shutil, "rmtree", lambda *_, **__: None)
    path = sealed_with(tmp_path, tar_with(member("a", b"1"), member("../b", b"2")))
    with pytest.raises(logic.CryptoFileError, match=r"\.parcial-\w+ não pôde ser apagada"):
        extract(path, out)
    assert logic.leftovers(out) == list(out.iterdir())


CRASH = """\
import importlib, os, sys
name, source, target, count = sys.argv[1:]
folders = importlib.import_module(name)
seen = []
def step(self, stage, done=0, total=0):
    seen.append(stage)
    if seen.count("Descriptografando") == int(count):
        os._exit(7)
folders.Job.step = step
folders.save_decrypted(source, target, sys.stdin.readline().strip())
"""


@pytest.mark.parametrize("count", [3, 5])
def test_crash_while_extracting_never_looks_finished(tmp_path, out, count):
    path = sealed_with(tmp_path, tar_with(*(member(name, b"1") for name in "abcd")))
    done = subprocess.run(
        [sys.executable, "-c", CRASH, folders.__name__, path, out / "pasta", str(count)],
        input=PASSWORD,
        encoding="utf-8",
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONUTF8": "1"},
        timeout=60,
    )
    assert done.returncode == 7
    assert logic.leftovers(out) == list(out.iterdir()) and len(list(out.iterdir())) == 1


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Fotos.tar.age", "Fotos"), ("FOTOS.TAR.AGE", "FOTOS"), ("x.age", "x"), (".tar.age", "pasta")],
)
def test_suggested_folder_name(tmp_path, name, expected):
    assert folders.decrypted_name(name) == expected
    assert folders.is_folder(name) == name.lower().endswith(".tar.age")
    path = tmp_path / expected
    assert folders.free_path(path) == path
    path.mkdir()
    (tmp_path / f"{expected}-2").mkdir()
    assert folders.free_path(path) == tmp_path / f"{expected}-3"
