import os
from types import SimpleNamespace

import pytest

from .. import cloud


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    for name in cloud._VARIABLES:
        monkeypatch.delenv(name, raising=False)


def marks(monkeypatch, marked, attributes=0x10, tag=0):
    def lstat(path):
        special = path == marked
        return SimpleNamespace(
            st_file_attributes=attributes if special else 0x10, st_reparse_tag=tag if special else 0
        )

    monkeypatch.setattr(cloud, "os", SimpleNamespace(lstat=lstat, environ=os.environ))


def test_a_common_folder(folder, monkeypatch):
    marks(monkeypatch, None)
    assert not cloud.synced(folder)


@pytest.mark.parametrize(
    "mark",
    [{"attributes": 0x80010}, {"attributes": 0x400010}, {"tag": 0x9000001A}, {"tag": 0x9000601A}],
)
def test_the_mark_of_the_folder_or_of_one_above(folder, monkeypatch, mark):
    marks(monkeypatch, folder.parent, **mark)
    assert cloud.synced(folder)


def test_a_junction_is_not_a_cloud(folder, monkeypatch):
    marks(monkeypatch, folder, tag=0xA0000003)
    assert not cloud.synced(folder)


def test_inside_onedrive(folder, monkeypatch):
    marks(monkeypatch, None)
    monkeypatch.setenv("OneDrive", str(folder.parent))
    assert cloud.synced(folder)
    monkeypatch.setenv("OneDrive", str(folder / "outra"))
    assert not cloud.synced(folder)


def test_a_folder_that_vanished(folder):
    folder.rmdir()
    cloud.synced(folder)
