"""Cópia dos dados antes de uma versão nova os abrir."""

from __future__ import annotations

import errno
import shutil
import subprocess
import sys
from collections import namedtuple

import pytest

from featherbox import app as application
from featherbox.core import version_copy
from featherbox.core.paths import AppPaths
from featherbox.core.version_copy import VersionCopyError, copy_before, mark_opened
from featherbox.ui import dialogs

SECRET = "valor-inventado-0123456789"


@pytest.fixture
def paths(make_services):
    """Perfil com dados e credenciais, sem marca de versão, como o da 0.1.0."""
    services = make_services()
    services.settings.set_secret("openai_api_key", SECRET)
    services.tool_context("snippets").data.add("snippets", {"title": "Guardado"})
    services.shutdown()
    paths = services.paths
    (paths.root / ".env").write_text("X=1", "utf-8")
    return paths


def originals(paths) -> dict[str, bytes]:
    names = ("featherbox.duckdb", "chaves.sqlite3", "chave-dados.dpapi")
    return {name: (paths.root / name).read_bytes() for name in names}


def copies(paths) -> list[str]:
    folder = paths.root / "copias"
    return sorted(item.name for item in folder.iterdir()) if folder.exists() else []


def test_first_opening_copies_and_the_next_ones_do_not(paths):
    before = originals(paths)
    copied = copy_before(paths, "0.3.0")
    assert {file.name: file.read_bytes() for file in copied.iterdir()} == before
    assert originals(paths) == before and copies(paths) == [copied.name]
    mark_opened(paths, "0.3.0")
    assert copy_before(paths, "0.3.0") is None and copies(paths) == [copied.name]
    assert copy_before(paths, "0.3.1") and len(copies(paths)) == 2


def test_putting_the_copy_back_restores_the_old_state(paths, make_services):
    copied = copy_before(paths, "0.3.0")
    services = make_services()
    services.settings.set_secret("openai_api_key", "mudado")
    services.db.execute("DELETE FROM tool_data")
    services.db.execute("DROP TABLE artifacts")
    services.shutdown()
    for file in copied.iterdir():
        shutil.copyfile(file, paths.root / file.name)
    services = make_services()
    assert services.settings.get_secret("openai_api_key") == SECRET
    assert len(services.tool_context("snippets").data.items("snippets")) == 1


def test_pending_journals_are_copied_too(paths):
    (paths.root / "featherbox.duckdb.wal").write_bytes(b"wal")
    (paths.root / "chaves.sqlite3-journal").write_bytes(b"journal")
    names = {file.name for file in copy_before(paths, "0.3.0").iterdir()}
    assert {"featherbox.duckdb.wal", "chaves.sqlite3-journal"} <= names and ".env" not in names


def test_empty_profile_only_gets_the_mark(tmp_path):
    paths = AppPaths(tmp_path / "novo").ensure()
    assert copy_before(paths, "0.3.0") is None and copies(paths) == []
    mark_opened(paths, "0.3.0")
    assert (paths.root / "versao.txt").read_text() == "0.3.0"


def test_only_the_last_two_stay_and_nothing_else_is_touched(paths):
    kept = [copy_before(paths, f"0.3.{number}") for number in range(4)]
    foreign = paths.root / "copias" / "minhas-fotos"
    foreign.mkdir()
    interrupted = paths.root / "copias" / (kept[3].name + ".parcial")
    interrupted.mkdir()
    last = copy_before(paths, "0.4.0")
    assert copies(paths) == sorted([kept[3].name, last.name, foreign.name])


def test_version_that_never_opens_does_not_push_the_good_copies_out(paths):
    first = copy_before(paths, "0.3.0")
    mark_opened(paths, "0.3.0")
    second = copy_before(paths, "0.3.1")
    for _ in range(3):  # a 0.3.1 falha ao abrir os dados e a pessoa tenta de novo
        assert copy_before(paths, "0.3.1") is None
    assert copies(paths) == sorted([first.name, second.name])
    shutil.rmtree(second)
    assert copy_before(paths, "0.3.1")


@pytest.mark.parametrize("failure", ["espaço", "encheu", "recusa", "diferente"])
def test_failed_copy_changes_nothing_and_does_not_count(paths, monkeypatch, failure):
    good = [copy_before(paths, version).name for version in ("0.1.1", "0.1.2")]
    before = originals(paths)
    marker = (paths.root / "versao.txt").read_text()

    def fail(source, target):
        target.write_bytes(b"metade")
        raise OSError(errno.ENOSPC if failure == "encheu" else errno.EACCES, "x")

    with monkeypatch.context() as patch:
        if failure == "espaço":
            usage = namedtuple("usage", "total used free")(1, 1, 1000)
            patch.setattr(version_copy.shutil, "disk_usage", lambda path: usage)
        elif failure == "diferente":
            patch.setattr(version_copy, "flush_to_disk", lambda path: path.write_bytes(b"outro"))
        else:
            patch.setattr(version_copy, "_copy", fail)
        with pytest.raises(VersionCopyError) as caught:
            copy_before(paths, "0.3.0")
    expected = {"espaço": "MB livres", "encheu": "O disco encheu."}
    assert expected.get(failure, "Não foi possível gravar") in str(caught.value)
    assert originals(paths) == before and set(good) <= set(copies(paths))
    assert (paths.root / "versao.txt").read_text() == marker
    done = copy_before(paths, "0.3.0")
    assert copies(paths) == sorted([good[1], done.name])


@pytest.mark.skipif(sys.platform != "win32", reason="junções do Windows")
def test_junctions_are_never_followed(paths, tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "a.txt").write_bytes(b"do usuario")

    def junction(link):
        command = ["cmd", "/c", "mklink", "/J", str(link), str(outside)]
        subprocess.run(command, check=True, capture_output=True)

    old = copy_before(paths, "0.1.1")
    junction(old / "dentro")
    junction(paths.root / "copias" / (old.name + ".parcial"))
    copy_before(paths, "0.1.2")
    copy_before(paths, "0.1.3")
    assert len(copies(paths)) == 2 and old.name not in copies(paths)

    root = tmp_path / "programa"
    (root / "app").mkdir(parents=True)
    junction(root / "anterior")
    version_copy.remove_previous(root)
    assert not (root / "anterior").exists() and (outside / "a.txt").read_bytes() == b"do usuario"

    shutil.rmtree(paths.root / "copias")
    junction(paths.root / "copias")
    with pytest.raises(VersionCopyError, match="atalho"):
        copy_before(paths, "0.3.0")
    assert [file.name for file in outside.iterdir()] == ["a.txt"]


def test_previous_program_is_removed_only_beside_the_current_one(tmp_path):
    (tmp_path / "anterior").mkdir()
    version_copy.remove_previous(tmp_path)
    assert (tmp_path / "anterior").exists()
    (tmp_path / "app").mkdir()
    version_copy.remove_previous(tmp_path)
    assert not (tmp_path / "anterior").exists() and (tmp_path / "app").exists()


@pytest.mark.parametrize("choice", [True, False])
def test_app_asks_when_there_is_no_copy(paths, monkeypatch, choice):
    asked = []

    def ask(parent, title, text, action, refuse):
        asked.append((text, action, refuse))
        return choice

    def fail(*args):
        raise VersionCopyError("O disco encheu.")

    monkeypatch.setattr(dialogs, "confirm", ask)
    monkeypatch.setattr(application, "copy_before", fail)
    assert application.copy_data(paths) is choice
    ((text, action, refuse),) = asked
    assert "O disco encheu." in text and (action, refuse) == ("Abrir sem a cópia", "Sair")
