import os
import sys
from collections import Counter

import pytest

from .. import plan

windows = pytest.mark.skipif(sys.platform != "win32", reason="só existe no Windows")


def write(folder, *names):
    """Cria arquivos fictícios e devolve os caminhos."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text(name, encoding="utf-8")
    return [folder / name for name in names]


def found(items):
    return [item.path.name for item in items]


@pytest.fixture
def listed(monkeypatch):
    """Conta quantas vezes cada pasta é listada."""
    counter = Counter()

    def scandir(path):
        counter[str(path)] += 1
        return os.scandir(path)

    monkeypatch.setattr(plan, "_scandir", scandir)
    return counter


def forbid_open(monkeypatch):
    """A partir daqui, abrir qualquer arquivo é erro."""

    def refuse(*args, **kwargs):
        raise AssertionError("abriu um arquivo")

    for target in ("builtins.open", "io.open", "os.open"):
        monkeypatch.setattr(target, refuse)


def test_collect_records_what_identifies_each_file(tmp_path):
    (path,) = write(tmp_path, "a.txt")
    ((item,), warnings) = plan.collect([path])
    info = os.stat(path)
    assert item == plan.Item(path, info.st_dev, info.st_ino, 5, info.st_mtime_ns)
    assert item.file_id and warnings == []


def test_a_folder_gives_its_files_in_natural_order(tmp_path):
    write(tmp_path, "foto10.jpg", "foto2.jpg", "Foto1.jpg")
    write(tmp_path / "dentro", "b.txt")
    items, warnings = plan.collect([tmp_path])
    assert found(items) == ["Foto1.jpg", "foto2.jpg", "foto10.jpg"]
    assert warnings == ["1 subpasta ficou de fora."]


def test_recursive_enters_subfolders(tmp_path):
    write(tmp_path, "a.txt")
    write(tmp_path / "x" / "y", "c.txt")
    write(tmp_path / "x", "b.txt")
    items, warnings = plan.collect([tmp_path], recursive=True)
    assert found(items) == ["a.txt", "b.txt", "c.txt"]
    assert warnings == []


def test_the_same_file_chosen_twice_enters_once(tmp_path):
    (path,) = write(tmp_path / "x", "a.txt")
    other = tmp_path / "x" / ".." / "x" / "a.txt"
    items, warnings = plan.collect([path, other, path.parent, tmp_path], recursive=True)
    assert found(items) == ["a.txt"]
    assert warnings == []


@windows
def test_the_name_is_the_one_on_disk(tmp_path):
    write(tmp_path / "Pasta", "Foto.JPG", "b.txt")
    typed = [tmp_path / "pasta" / "foto.jpg", tmp_path / "PASTA" / "B.TXT"]
    items, _ = plan.collect(typed)
    assert found(items) == ["Foto.JPG", "b.txt"]
    assert str(items[0].path.parent) == str(items[1].path.parent)


def test_hard_links_are_two_names(tmp_path):
    (path,) = write(tmp_path, "a.txt")
    os.link(path, tmp_path / "b.txt")
    items, _ = plan.collect([tmp_path])
    assert found(items) == ["a.txt", "b.txt"]
    assert items[0].file_id == items[1].file_id


def test_missing_and_unreadable(tmp_path):
    missing = [tmp_path / "a.txt", tmp_path / "b.txt", tmp_path / "nada" / "c.txt"]
    assert plan.collect(missing) == (
        [],
        ["2 itens não foram encontrados.", "1 pasta não pôde ser lida."],
    )


@windows
def test_junctions_are_not_followed(tmp_path):
    import _winapi

    write(tmp_path / "fora", "segredo.txt")
    write(tmp_path / "lote", "a.txt")
    link = tmp_path / "lote" / "juncao"
    _winapi.CreateJunction(str(tmp_path / "fora"), str(link))
    items, warnings = plan.collect([tmp_path / "lote", link], recursive=True)
    assert found(items) == ["a.txt"]
    assert warnings == ["1 atalho ou junção ficou de fora."]


def test_symbolic_links_are_left_out(tmp_path):
    (path,) = write(tmp_path / "fora", "a.txt")
    link = tmp_path / "atalho.txt"
    try:
        link.symlink_to(path)
    except OSError:
        pytest.skip("o Windows só cria atalhos simbólicos no modo de desenvolvedor")
    assert plan.collect([link]) == ([], ["1 atalho ou junção ficou de fora."])


@windows
def test_hidden_and_system_are_left_out(tmp_path):
    import ctypes

    paths = write(tmp_path, "a.txt", "oculto.txt", "sistema.txt")
    write(tmp_path / "pasta", "b.txt")
    marks = ((paths[1], 2), (paths[2], 4), (tmp_path / "pasta", 2))
    for path, attribute in marks:
        assert ctypes.windll.kernel32.SetFileAttributesW(str(path), attribute)
    items, warnings = plan.collect([tmp_path], recursive=True)
    assert found(items) == ["a.txt"]
    assert warnings == ["3 itens ocultos ou do sistema ficaram de fora."]


class Entry:
    """Item de listagem com atributos que não dá para criar num disco comum."""

    name = "x"

    def __init__(self, attributes, tag=0, mode=0o100644):
        self.info = type(
            "Info", (), {"st_file_attributes": attributes, "st_reparse_tag": tag, "st_mode": mode}
        )

    def stat(self, follow_symlinks=True):
        assert not follow_symlinks
        return self.info

    def is_symlink(self):
        return False

    is_junction = is_symlink


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (Entry(0x20), ""),
        (Entry(0x400 | 0x1000 | 0x400000, 0x9000601A), ""),  # OneDrive: só o conteúdo na nuvem
        (Entry(0x40000), "cloud"),
        (Entry(0x400, 0xA000001D), "link"),
        (Entry(0x20, mode=0o010644), "other"),
    ],
)
def test_cloud_files_and_other_reparse_points(entry, reason):
    assert plan._refusal(entry) == reason


def test_collect_never_opens_a_file(tmp_path, monkeypatch):
    write(tmp_path, "a.txt", "b.txt")
    with monkeypatch.context() as patch:
        forbid_open(patch)
        items, _ = plan.collect([tmp_path])
    assert len(items) == 2


def test_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "MAX_ITEMS", 3)
    write(tmp_path, *(f"{number}.txt" for number in range(5)))
    items, warnings = plan.collect([tmp_path], recursive=True)
    assert found(items) == ["0.txt", "1.txt", "2.txt"]
    assert warnings == ["O limite é de 3 arquivos por vez; ficaram de fora: 2."]
    write(tmp_path / "x", "a.txt")
    _, warnings = plan.collect([tmp_path], recursive=True)
    assert warnings == ["O limite é de 3 arquivos por vez; ficaram de fora: pelo menos 2."]


def test_each_folder_is_listed_once(tmp_path, listed):
    paths = write(tmp_path, *(f"{number}.txt" for number in range(50)))
    items, _ = plan.collect(paths)
    assert len(items) == 50
    assert listed == {str(tmp_path): 1}
