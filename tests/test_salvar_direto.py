"""Gravação direta no destino: nada na Lixeira e nenhum arquivo pela metade."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from featherbox_kit.files import FileError
from featherbox_kit.qt.host import StandaloneContext


@pytest.fixture
def app(services):
    trash = services.trash

    def leftovers() -> list:
        return [
            *trash.staging_dir.iterdir(),
            *trash.temp_root.iterdir(),
            *services.db.execute("SELECT id FROM artifacts"),
        ]

    return SimpleNamespace(
        files=services.tool_context("qr_code").files,
        internal=lambda: [trash.staging_dir, trash.temp_root],
        leftovers=leftovers,
    )


@pytest.fixture
def standalone():
    context = StandaloneContext("exemplo")
    folder = context.files.folder
    yield SimpleNamespace(
        files=context.files,
        internal=lambda: [folder],
        leftovers=lambda: list(folder.iterdir()),
    )
    context.close()


@pytest.fixture(params=["app", "standalone"])
def case(request):
    return request.getfixturevalue(request.param)


@pytest.fixture
def folder(tmp_path):
    result = tmp_path / "escolhida pelo usuário"
    result.mkdir()
    return result


def test_only_the_destination_is_left(case, folder):
    target = folder / "relatório.txt"
    with case.files.saving_to(target) as partial:
        partial.write_bytes(b"conteudo")
        assert partial.parent == folder and partial.suffix == ".txt"
        assert not target.exists()
        assert case.leftovers() == []
    assert list(folder.iterdir()) == [target]
    assert target.read_bytes() == b"conteudo"
    assert case.leftovers() == []


def test_destination_may_be_text(case, folder):
    with case.files.saving_to(str(folder / "a.txt")) as partial:
        partial.write_bytes(b"x")
    assert (folder / "a.txt").read_bytes() == b"x"


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_failure_keeps_the_old_file(case, folder, error):
    target = folder / "a.txt"
    target.write_bytes(b"antigo")
    with pytest.raises(error), case.files.saving_to(target, replace=True) as partial:
        partial.write_bytes(b"pela metade")
        raise error
    assert list(folder.iterdir()) == [target]
    assert target.read_bytes() == b"antigo"
    assert case.leftovers() == []


def test_existing_file_needs_replace(case, folder):
    target = folder / "a.txt"
    target.write_bytes(b"antigo")
    with pytest.raises(FileExistsError), case.files.saving_to(target):
        pytest.fail("não deveria começar")
    assert target.read_bytes() == b"antigo"
    with case.files.saving_to(target, replace=True) as partial:
        partial.write_bytes(b"novo")
    assert target.read_bytes() == b"novo"
    assert list(folder.iterdir()) == [target]


def test_internal_folders_are_refused(case, folder):
    for internal in case.internal():
        (internal / "sub").mkdir()
        for name in ("a.txt", "sub/a.txt", "sub/../a.txt"):
            target = internal / name
            with pytest.raises(FileError), case.files.saving_to(target, replace=True):
                pytest.fail("não deveria começar")
        assert [p.name for p in internal.rglob("*")] == ["sub"]
