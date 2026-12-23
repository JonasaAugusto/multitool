"""Gravação de arquivos e peças da linha de comando do kit."""

from __future__ import annotations

import os

import pytest

from featherbox_kit.files import FileError, saving_to


# -- saving_to -----------------------------------------------------------------
def test_saving_uses_a_partial_with_the_same_extension(tmp_path):
    target = tmp_path / "foto.PNG"
    with saving_to(target) as partial:
        assert partial.parent == tmp_path and partial.suffix == ".PNG"
        assert not partial.exists() and not target.exists()
        partial.write_bytes(b"novo")
        assert not target.exists()
    assert target.read_bytes() == b"novo" and os.listdir(tmp_path) == ["foto.PNG"]


@pytest.mark.parametrize("error", [ValueError, KeyboardInterrupt])
@pytest.mark.parametrize("old", [None, b"antigo"])
def test_failure_leaves_no_partial_and_keeps_the_old_file(tmp_path, error, old):
    target = tmp_path / "a.txt"
    if old:
        target.write_bytes(old)
    with pytest.raises(error), saving_to(target, replace=True) as partial:
        partial.write_bytes(b"meta")
        raise error
    assert os.listdir(tmp_path) == (["a.txt"] if old else [])
    assert not old or target.read_bytes() == old


def test_replace_swaps_the_file(tmp_path):
    target = tmp_path / "a.txt"
    target.write_bytes(b"antigo")
    with saving_to(target, replace=True) as partial:
        partial.write_bytes(b"novo")
        assert target.read_bytes() == b"antigo"
    assert target.read_bytes() == b"novo" and os.listdir(tmp_path) == ["a.txt"]


def test_existing_file_is_refused_before_the_work(tmp_path):
    target = tmp_path / "a.txt"
    target.write_bytes(b"antigo")
    with pytest.raises(FileExistsError) as caught, saving_to(target):
        pytest.fail("não devia começar")
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"antigo" and os.listdir(tmp_path) == ["a.txt"]


def test_file_created_during_the_work_is_not_overwritten(tmp_path):
    target = tmp_path / "a.txt"
    with pytest.raises(FileExistsError) as caught, saving_to(target) as partial:
        partial.write_bytes(b"novo")
        target.write_bytes(b"de outro")
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"de outro" and os.listdir(tmp_path) == ["a.txt"]


def test_folder_is_never_replaced(tmp_path):
    with pytest.raises(FileError, match="arquivo comum"), saving_to(tmp_path, replace=True):
        pytest.fail("não devia começar")


def test_missing_folder_is_refused_before_the_work(tmp_path):
    with pytest.raises(FileNotFoundError), saving_to(tmp_path / "nao" / "a.txt"):
        pytest.fail("não devia começar")
    assert not os.listdir(tmp_path)
