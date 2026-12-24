import tempfile

import pytest

from featherbox_kit.data import JsonData

from ..journal import Journal


@pytest.fixture(autouse=True)
def lock_folder(tmp_path_factory, monkeypatch):
    """A trava entre programas fica dentro da pasta de testes."""
    folder = tmp_path_factory.mktemp("trava")
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "Pasta de ação"
    path.mkdir()
    return path


@pytest.fixture
def book(tmp_path):
    return Journal(JsonData(tmp_path / "diário" / "histórico.json"))
