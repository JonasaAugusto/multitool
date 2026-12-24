import os
import sys
import unicodedata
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


def preview(folder, changes, **options):
    """Prévia de todos os arquivos da pasta, com os nomes novos dados pelo nome atual."""
    items, _ = plan.collect([folder])
    return plan.build(items, {folder / old: new for old, new in changes.items()}, **options)


def statuses(result):
    return {row.item.path.name: row.status for row in result.rows}


def reasons(result):
    return {row.item.path.name: row.reason for row in result.rows if row.reason}


def test_simple_change(tmp_path):
    write(tmp_path, "a.txt", "b.txt")
    result = preview(tmp_path, {"a.txt": "c.txt", "b.txt": "b.txt"})
    assert statuses(result) == {"a.txt": "muda", "b.txt": "igual"}
    assert (result.ready, result.changes) == (True, 1)
    assert sorted(os.listdir(tmp_path)) == ["a.txt", "b.txt"]


def test_nothing_to_change_is_not_ready(tmp_path):
    write(tmp_path, "a.txt")
    assert not preview(tmp_path, {}).ready
    assert not plan.build([], {}).ready


@pytest.mark.parametrize(
    "changes",
    [
        {"a.txt": "b.txt", "b.txt": "a.txt"},
        {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "a.txt"},
        {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "d.txt"},
        {"a.txt": "B.txt", "b.txt": "A.txt"},
    ],
)
def test_swaps_and_chains_are_allowed(tmp_path, changes):
    write(tmp_path, *changes)
    result = preview(tmp_path, changes)
    assert result.ready and result.changes == len(changes)


def test_only_case_or_accent_form_changes(tmp_path):
    decomposed = unicodedata.normalize("NFD", "cópia.txt")
    write(tmp_path, "foto.txt", decomposed)
    result = preview(tmp_path, {"foto.txt": "Foto.txt", decomposed: "cópia.txt"})
    assert result.ready and result.changes == 2


def test_new_names_are_always_composed(tmp_path):
    write(tmp_path, "a.txt")
    result = preview(tmp_path, {"a.txt": unicodedata.normalize("NFD", "ação.txt")})
    assert result.rows[0].new_name == "ação.txt"


@pytest.mark.parametrize("second", ["é.txt", "É.txt", "e\u0301.txt"])
def test_two_files_to_the_same_name_block_each_other(tmp_path, second):
    write(tmp_path, "a.txt", "b.txt")
    result = preview(tmp_path, {"a.txt": "é.txt", "b.txt": second})
    assert reasons(result) == {
        "a.txt": '"b.txt" receberia o mesmo nome.',
        "b.txt": '"a.txt" receberia o mesmo nome.',
    }
    assert not result.ready


@pytest.mark.parametrize("wanted", ["fora.txt", "FORA.txt"])
def test_name_of_a_file_outside_the_batch(tmp_path, wanted):
    path, _ = write(tmp_path, "a.txt", "fora.txt")
    items, _ = plan.collect([path])
    result = plan.build(items, {path: wanted})
    assert reasons(result) == {"a.txt": 'O nome já é de "fora.txt".'}


def test_name_of_a_folder(tmp_path):
    write(tmp_path, "a.txt")
    (tmp_path / "b.txt").mkdir()
    assert reasons(preview(tmp_path, {"a.txt": "b.txt"})) == {"a.txt": 'O nome já é de "b.txt".'}


def test_same_looking_name_with_the_other_accent_form(tmp_path):
    write(tmp_path, "a.txt", unicodedata.normalize("NFD", "é.txt"))
    assert not preview(tmp_path, {"a.txt": "é.txt"}).ready


def test_name_of_an_unselected_file_blocks_the_whole_chain(tmp_path):
    write(tmp_path, "a.txt", "b.txt", "c.txt")
    result = preview(tmp_path, {"a.txt": "b.txt", "b.txt": "c.txt"})
    assert reasons(result) == {
        "a.txt": 'O nome já é de "b.txt", que não vai mudar de nome.',
        "b.txt": 'O nome já é de "c.txt", que não vai mudar de nome.',
    }


def test_file_with_a_refused_name_keeps_the_current_one(tmp_path):
    write(tmp_path, "a.txt", "b.txt")
    result = preview(tmp_path, {"a.txt": "b.txt", "b.txt": "CON.txt"})
    assert statuses(result) == {"a.txt": "bloqueado", "b.txt": "bloqueado"}


def test_the_same_name_in_different_folders_is_fine(tmp_path):
    write(tmp_path / "x", "a.txt")
    write(tmp_path / "y", "b.txt")
    items, _ = plan.collect([tmp_path], recursive=True)
    assert plan.build(items, {item.path: "novo.txt" for item in items}).ready


@pytest.mark.parametrize(
    "wanted",
    [
        "../b.txt",
        "..\\b.txt",
        "x/b.txt",
        "C:\\b.txt",
        "a.txt:b.txt",
        "..",
        "",
        "nul.txt",
        "b\u202e.txt",
    ],
)
def test_refused_names_block_the_row(tmp_path, wanted):
    write(tmp_path, "a.txt")
    result = preview(tmp_path, {"a.txt": wanted})
    assert statuses(result) == {"a.txt": "bloqueado"} and reasons(result)


def test_deceptive_names_are_shown_in_the_open(tmp_path):
    write(tmp_path, "a.txt", "b\u202e.txt")
    result = preview(tmp_path, {"a.txt": "c.txt", "b\u202e.txt": "c.txt"})
    assert reasons(result)["a.txt"] == '"b[U+202E].txt" receberia o mesmo nome.'


def test_long_path_blocks_the_row(tmp_path):
    write(tmp_path, "a.txt")
    result = preview(tmp_path, {"a.txt": "n" * 250 + ".txt"})
    assert "caminho completo" in reasons(result)["a.txt"]


def test_folder_that_changed_after_reading(tmp_path):
    paths = write(tmp_path / "x", "a.txt", "b.txt")
    items, _ = plan.collect(paths)
    paths[0].unlink()
    changes = {paths[0]: "c.txt", paths[1]: "a.txt"}
    result = plan.build(items, changes)
    assert reasons(result) == {"a.txt": "O arquivo não está mais na pasta."}
    paths[1].unlink()
    paths[1].parent.rmdir()
    assert set(reasons(plan.build(items, changes)).values()) == {"A pasta não pôde ser lida."}


def test_short_name_of_another_file(tmp_path, monkeypatch):
    write(tmp_path, "a.txt")
    assert preview(tmp_path, {"a.txt": "ARQUIV~1.txt"}).ready
    monkeypatch.setattr(os.path, "lexists", lambda path: path.name == "ARQUIV~1.txt")
    assert "nome curto" in reasons(preview(tmp_path, {"a.txt": "ARQUIV~1.txt"}))["a.txt"]


def test_five_thousand_files_read_the_folder_once(tmp_path, listed):
    items = [plan.Item(tmp_path / f"{n}.txt", 1, n + 1, 0, 0) for n in range(5000)]
    for item in items:
        item.path.touch()
    result = plan.build(items, {item.path: f"{n + 1}.txt" for n, item in enumerate(items)})
    assert result.ready and result.changes == 5000
    assert listed == {str(tmp_path): 1}
    (tmp_path / "5000.txt").touch()  # o último esbarra num arquivo que não sai: tudo para
    result = plan.build(items, {item.path: f"{n + 1}.txt" for n, item in enumerate(items)})
    assert result.changes == 0
    assert listed == {str(tmp_path): 2}


KEPT = "A extensão original foi mantida."


@pytest.mark.parametrize(
    ("current", "wanted", "new", "reason"),
    [
        ("a.jpg", "b.jpg", "b.jpg", ""),
        ("a.jpg", "b.png", "b.jpg", KEPT),
        ("a.jpg", "b", "b.jpg", KEPT),
        ("a.JPG", "b.jpg", "b.JPG", KEPT),
        ("a.exe", "b.jpg", "b.exe", KEPT),
        ("a.jpg", "1. Praia", "1. Praia.jpg", KEPT),
        ("a.jpg", "ata v1.2", "ata v1.2.jpg", KEPT),
        ("a.tar.gz", "b.gz", "b.tar.gz", KEPT),
        ("a.tar.gz", "b.tar.gz", "b.tar.gz", ""),
        ("LEIAME", "b.exe", "b", KEPT),
        ("LEIAME", "Leia-me", "Leia-me", ""),
    ],
)
def test_extension_is_kept(tmp_path, current, wanted, new, reason):
    write(tmp_path, current)
    (row,) = preview(tmp_path, {current: wanted}).rows
    assert (row.new_name, row.status, row.reason) == (new, "muda", reason)


def test_only_the_extension_was_asked_to_change(tmp_path):
    write(tmp_path, "a.jpg")
    (row,) = preview(tmp_path, {"a.jpg": "a.png"}).rows
    assert (row.new_name, row.status, row.reason) == ("a.jpg", "igual", KEPT)


def test_extension_changes_only_when_allowed(tmp_path):
    write(tmp_path, "foto.JPG", "a.txt")
    changes = {"foto.JPG": "Foto.jpg", "a.txt": "a.md"}
    result = preview(tmp_path, changes, allow_extension=True)
    assert result.ready
    assert [row.new_name for row in result.rows] == ["a.md", "Foto.jpg"]
    assert "extensão vai mudar" in result.rows[0].reason
    assert result.rows[1].reason == ""


@pytest.mark.parametrize("allowed", [False, True])
def test_a_name_that_is_only_the_extension_is_blocked(tmp_path, allowed):
    write(tmp_path, "a.jpg")
    result = preview(tmp_path, {"a.jpg": ".jpg"}, allow_extension=allowed)
    assert "vazio" in reasons(result)["a.jpg"]


def test_dot_files_need_permission(tmp_path):
    write(tmp_path, ".modelo")
    changes = {".modelo": "novo.modelo"}
    if sys.platform != "win32":
        pytest.skip("fora do Windows, o arquivo é oculto e fica de fora")
    assert not preview(tmp_path, changes).ready
    assert preview(tmp_path, changes, allow_extension=True).ready


def test_kept_extension_still_reveals_the_conflict(tmp_path):
    write(tmp_path, "a.jpg", "b.jpg")
    result = preview(tmp_path, {"a.jpg": "x.png", "b.jpg": "x.gif"})
    assert set(statuses(result).values()) == {"bloqueado"}
