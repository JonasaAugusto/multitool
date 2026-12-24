import os
import sys
import threading
import time

import pytest

from .. import logic

CLUSTER = 4096
windows = pytest.mark.skipif(sys.platform != "win32", reason="só existe no Windows")


@pytest.fixture(autouse=True)
def fixed_cluster(monkeypatch):
    monkeypatch.setattr(logic, "_cluster_size", lambda path: CLUSTER)


def write(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def scan(root):
    return logic.scan(root, logic.Progress(), threading.Event())


def child(folder, name):
    return next(item for item in folder.folders if item.name == name)


def refuse(monkeypatch, name, error):
    """Faz a listagem das pastas chamadas ``name`` falhar."""

    def scandir(path):
        if os.path.basename(path) == name:
            raise error
        return os.scandir(path)

    monkeypatch.setattr(logic, "_scandir", scandir)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (1023, "1023 bytes"),
        (1024, "1,0 KB"),
        (1024**2 - 1, "1,0 MB"),
        (3 * 1024**3 // 2, "1,5 GB"),
        (5000 * 1024**5, "5000,0 PB"),
    ],
)
def test_format_size(value, text):
    assert logic.format_size(value) == text


def test_visible_marks_control_and_direction_characters():
    assert logic.visible("foto\u202egpj.exe") == "foto<U+202E>gpj.exe"
    assert logic.visible("a\x1b[2J\nb\ud800") == "a<U+001B>[2J<U+000A>b<U+D800>"
    assert logic.visible("Férias, praia 👨\u200d👩.png") == "Férias, praia 👨\u200d👩.png"


def test_adds_up_subfolders(tmp_path):
    write(tmp_path / "a.txt", 10)
    write(tmp_path / "vazio.txt", 0)
    write(tmp_path / "sub" / "b.bin", CLUSTER + 1)
    write(tmp_path / "sub" / "fundo" / "c.bin", CLUSTER)
    progress = logic.Progress()
    report = logic.scan(tmp_path, progress, threading.Event())
    root, sub = report.root, child(report.root, "sub")
    assert (root.file_count, root.logical) == (4, 10 + 2 * CLUSTER + 1)
    assert (sub.file_count, sub.logical) == (2, 2 * CLUSTER + 1)
    if sys.platform == "win32":
        assert (root.allocated, sub.allocated) == (4 * CLUSTER, 3 * CLUSTER)
    assert not root.partial and report.errors == () and report.error_count == 0
    assert (progress.files, progress.folders) == (4, 3)
    assert progress.allocated == root.allocated
    assert child(sub, "fundo").path() == str(tmp_path / "sub" / "fundo")


def test_keeps_the_largest_files_and_sums_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "LARGEST_PER_FOLDER", 2)
    monkeypatch.setattr(logic, "LARGEST_FILES", 3)
    for number in range(1, 6):
        write(tmp_path / f"{number}.bin", number * CLUSTER)
    write(tmp_path / "sub" / "g.bin", 9 * CLUSTER)
    report = scan(tmp_path)
    assert [item.name for item in report.root.largest] == ["5.bin", "4.bin"]
    assert (report.root.other_files, report.root.other_allocated) == (3, 6 * CLUSTER)
    paths = [path for path, _ in report.largest_files]
    assert paths == [str(tmp_path / name) for name in ("sub/g.bin", "5.bin", "4.bin")]


@windows
def test_junctions_are_neither_followed_nor_counted(tmp_path):
    import _winapi

    write(tmp_path / "a" / "x.bin", 10)
    (tmp_path / "b").mkdir()
    _winapi.CreateJunction(str(tmp_path / "a"), str(tmp_path / "b" / "irma"))
    _winapi.CreateJunction(str(tmp_path / "b"), str(tmp_path / "b" / "pai"))
    report = scan(tmp_path)
    assert (report.root.file_count, report.links_skipped) == (1, 2)
    assert child(report.root, "b").folders == [] and not report.root.partial
    with pytest.raises(logic.DiskError) as error:
        scan(tmp_path / "b" / "irma")
    assert str(error.value).endswith(str(tmp_path / "a"))


def test_symbolic_links_are_neither_followed_nor_counted(tmp_path):
    write(tmp_path / "a" / "x.bin", 10)
    try:
        os.symlink(tmp_path / "a", tmp_path / "pasta", target_is_directory=True)
        os.symlink(tmp_path / "a" / "x.bin", tmp_path / "arquivo")
    except OSError:
        pytest.skip("esta conta não pode criar links simbólicos")
    report = scan(tmp_path)
    assert (report.root.file_count, report.links_skipped) == (1, 2)


def test_only_name_surrogates_are_links():
    def info(attributes, tag):
        return type("Info", (), {"st_file_attributes": attributes, "st_reparse_tag": tag})

    assert logic._is_surrogate(info(0x400, 0xA0000003))  # junção
    assert logic._is_surrogate(info(0x400, 0xA000001D))  # link do WSL
    assert not logic._is_surrogate(info(0x400, 0x9000601A))  # OneDrive
    assert not logic._is_surrogate(info(0x400, 0x80000017))  # compactação do sistema
    assert not logic._is_surrogate(info(0x20, 0))


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (PermissionError(13, "Permission denied"), "sem permissão"),
        (FileNotFoundError(2, "No such file"), "sumiu durante a análise"),
    ],
)
def test_folder_that_cannot_be_read_is_reported(tmp_path, monkeypatch, error, reason):
    write(tmp_path / "ok" / "a.bin", 10)
    write(tmp_path / "x" / "fechada" / "b.bin", 10)
    refuse(monkeypatch, "fechada", error)
    report = scan(tmp_path)
    assert (report.root.file_count, report.error_count) == (1, 1)
    assert report.errors == (f"{tmp_path / 'x' / 'fechada'}: {reason}",)
    x = child(report.root, "x")
    assert child(x, "fechada").partial and x.partial and report.root.partial
    assert not child(report.root, "ok").partial


def test_error_messages_are_limited_but_all_are_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "MAX_ERRORS", 2)
    for number in range(4):
        (tmp_path / str(number) / "fechada").mkdir(parents=True)
    refuse(monkeypatch, "fechada", PermissionError(13, "x"))
    report = scan(tmp_path)
    assert (len(report.errors), report.error_count) == (2, 4)


def test_invalid_roots(tmp_path):
    with pytest.raises(logic.DiskError, match="não existe"):
        scan(tmp_path / "nada")
    with pytest.raises(logic.DiskError, match="não é uma pasta"):
        scan(write(tmp_path / "a.txt", 1))


def test_paths_over_260_characters(tmp_path):
    deep = tmp_path
    for _ in range(6):
        deep = deep / ("p" * 60)
    os.makedirs(logic._long(str(deep)))
    with open(logic._long(str(deep / "a.bin")), "wb") as file:
        file.write(b"x" * 10)
    report = scan(tmp_path)
    assert report.root.file_count == 1 and report.errors == ()
    assert report.largest_files[0][0] == str(deep / "a.bin")


@windows
def test_long_prefix_is_added_and_removed():
    for path, long in [
        ("C:\\", "\\\\?\\C:\\"),
        ("C:\\a b", "\\\\?\\C:\\a b"),
        ("\\\\servidor\\pasta", "\\\\?\\UNC\\servidor\\pasta"),
    ]:
        assert logic._long(path) == long and logic._long(long) == long
        assert logic._shown(long) == path


@windows
def test_cluster_size_comes_from_the_volume(tmp_path, monkeypatch):
    monkeypatch.undo()
    size = logic._cluster_size(logic._long(str(tmp_path)))
    assert size >= 512 and size & (size - 1) == 0


def test_the_tree_is_left_as_it_was(tmp_path):
    write(tmp_path / "a.txt", 10)
    write(tmp_path / "sub" / "b.bin", 5000)

    def state():
        paths = [tmp_path, *sorted(tmp_path.rglob("*"))]
        return [
            (path, path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
            for path in paths
        ]

    before = state()
    scan(tmp_path)
    assert state() == before


def pretend(monkeypatch, attributes):
    """Dá atributos do Windows aos arquivos e às pastas, pelo tamanho ou por serem pastas."""
    original = logic._attributes
    monkeypatch.setattr(logic, "_WINDOWS", True)
    monkeypatch.setattr(logic, "_long", os.path.abspath)

    def fake(info):
        return attributes(info) or original(info)

    monkeypatch.setattr(logic, "_attributes", fake)


@pytest.mark.parametrize("attribute", [0x1000, 0x400000])
def test_online_only_file_counts_what_it_takes_on_disk(tmp_path, monkeypatch, attribute):
    cloud = write(tmp_path / "nuvem.bin", 5000)
    write(tmp_path / "local.bin", 10)
    asked = []

    def size_on_disk(path):
        asked.append(logic._shown(path))
        return 512

    pretend(monkeypatch, lambda info: attribute if info.st_size == 5000 else 0)
    monkeypatch.setattr(logic, "_size_on_disk", size_on_disk)
    report = scan(tmp_path)
    assert asked == [str(cloud)]  # os comuns não pagam pela pergunta
    assert (report.root.allocated, report.root.logical) == (CLUSTER + 512, 5010)
    assert report.online_only_logical == 5000
    assert {item.name: item.online_only for item in report.root.largest} == {
        "nuvem.bin": True,
        "local.bin": False,
    }


@pytest.mark.parametrize(("attribute", "allocated"), [(0x1000, 0), (0x800, 2 * CLUSTER)])
def test_when_the_system_does_not_tell_the_size(tmp_path, monkeypatch, attribute, allocated):
    write(tmp_path / "a.bin", 5000)
    pretend(monkeypatch, lambda info: attribute if info.st_size == 5000 else 0)
    monkeypatch.setattr(logic, "_size_on_disk", lambda path: None)
    assert scan(tmp_path).root.allocated == allocated


def test_nothing_that_would_be_downloaded_is_opened(tmp_path, monkeypatch):
    write(tmp_path / "a.bin", 5000)
    write(tmp_path / "x" / "nuvem" / "b.bin", 10)
    mark = 10**18  # a data identifica a pasta que fingimos estar na nuvem
    os.utime(tmp_path / "x" / "nuvem", ns=(mark, mark))
    listed = []

    def scandir(path):
        listed.append(os.path.basename(path))
        return os.scandir(path)

    def attributes(info):
        return 0x40000 if info.st_size == 5000 or info.st_mtime_ns == mark else 0

    pretend(monkeypatch, attributes)
    monkeypatch.setattr(logic, "_scandir", scandir)
    monkeypatch.setattr(logic, "_size_on_disk", lambda path: pytest.fail("abriria o arquivo"))
    report = scan(tmp_path)
    assert listed == [tmp_path.name, "x"]
    assert (report.root.allocated, report.root.file_count) == (0, 1)
    assert report.error_count == 1 and "só existe na nuvem" in report.errors[0]
    assert report.root.partial and child(child(report.root, "x"), "nuvem").partial


@windows
def test_real_size_on_disk_of_a_sparse_file(tmp_path):
    import subprocess

    path = write(tmp_path / "esparso.bin", 10)
    subprocess.run(["fsutil", "sparse", "setflag", str(path)], check=True, capture_output=True)
    with open(path, "r+b") as file:  # truncate() gravaria zeros, que o Windows só solta depois
        file.seek(50 * 1024**2 - 1)
        file.write(b"x")
    root = scan(tmp_path).root
    assert root.logical == 50 * 1024**2 and root.allocated < 1024**2
    assert logic._size_on_disk(str(tmp_path / "nada")) is None


def test_hard_link_is_counted_once(tmp_path):
    big = write(tmp_path / "a.bin", 2 * 1024**2)
    (tmp_path / "sub").mkdir()
    os.link(big, tmp_path / "sub" / "b.bin")
    write(tmp_path / "outro.bin", 2 * 1024**2)
    report = scan(tmp_path)
    assert (report.root.file_count, report.root.logical) == (2, 4 * 1024**2)
    assert len(report.largest_files) == 2


def test_hard_links_are_only_looked_up_in_large_local_files(tmp_path, monkeypatch):
    write(tmp_path / "pequeno.bin", 10)
    write(tmp_path / "nuvem.bin", 1024**2)
    pretend(monkeypatch, lambda info: 0x400000 if info.st_size == 1024**2 else 0)
    monkeypatch.setattr(logic, "_size_on_disk", lambda path: 0)
    monkeypatch.setattr(logic, "_stat", lambda *args, **kwargs: pytest.fail("não precisava"))
    assert scan(tmp_path).root.file_count == 2


def test_cancelling_between_folders_keeps_what_was_added(tmp_path, monkeypatch):
    write(tmp_path / "a.bin", 10)
    write(tmp_path / "x" / "b.bin", 10)
    write(tmp_path / "y" / "c.bin", 10)
    cancel = threading.Event()

    def scandir(path):
        if path != logic._long(str(tmp_path)):
            cancel.set()
        return os.scandir(path)

    monkeypatch.setattr(logic, "_scandir", scandir)
    report = logic.scan(tmp_path, logic.Progress(), cancel)
    assert report.cancelled and report.root.partial
    assert report.root.file_count == 2 and report.error_count == 0
    assert sorted(item.partial for item in report.root.folders) == [False, True]


def test_cancelling_inside_a_huge_folder_stops_early(tmp_path, monkeypatch):
    entry = next(os.scandir(write(tmp_path / "a.bin", 10).parent))
    cancel = threading.Event()

    class Endless:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def __iter__(self):
            return self

        def __next__(self):
            return entry

    monkeypatch.setattr(logic, "_scandir", lambda path: Endless())
    reports = []
    worker = threading.Thread(
        target=lambda: reports.append(logic.scan(tmp_path, logic.Progress(), cancel)), daemon=True
    )
    worker.start()
    time.sleep(0.1)
    cancel.set()
    worker.join(1)
    assert not worker.is_alive() and reports[0].cancelled and reports[0].root.file_count > 0


def test_largest_folders(tmp_path):
    write(tmp_path / "x" / "fundo" / "a.bin", 5 * CLUSTER)
    write(tmp_path / "x" / "b.bin", CLUSTER)
    write(tmp_path / "y" / "c.bin", 2 * CLUSTER)
    report = scan(tmp_path)
    assert [folder.name for folder in logic.largest_folders(report)] == ["x", "fundo", "y"]
    assert [folder.name for folder in logic.largest_folders(report, 1)] == ["x"]
