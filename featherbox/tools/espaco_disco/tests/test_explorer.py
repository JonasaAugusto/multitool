import ctypes
import sys
from types import SimpleNamespace

import pytest

from .. import explorer
from ..logic import DiskError

NAME = "João d'Ávila, cópia & 100%.txt"
windows = pytest.mark.skipif(sys.platform != "win32", reason="só existe no Windows")


@pytest.fixture
def path(tmp_path):
    file = tmp_path / NAME
    file.write_text("x")
    return str(file)


def test_the_opener_gets_the_path_untouched(path):
    opened = []
    explorer.reveal(path, opener=opened.append)
    assert opened == [path]


def test_missing_item(tmp_path):
    with pytest.raises(DiskError, match="não existe mais"):
        explorer.reveal(str(tmp_path / "nada"), opener=lambda path: pytest.fail("abriu"))


def test_other_systems(path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(DiskError, match="só funciona no Windows"):
        explorer.reveal(path)


@windows
@pytest.mark.parametrize("result", [0, -1])
def test_windows_selects_the_item_itself_and_frees_it(path, monkeypatch, result):
    """O caminho passa pelo Windows de verdade; só a abertura da janela é trocada."""
    ole32, shell32 = explorer._libraries()
    selected, freed = [], []

    def select(item, count, children, flags):
        text = ctypes.create_unicode_buffer(1024)
        assert shell32.SHGetPathFromIDListW(item, text)
        selected.append((text.value, count))
        return result

    def free(item):
        freed.append(item.value)
        ole32.CoTaskMemFree(item)

    fake_ole32 = SimpleNamespace(
        CoInitialize=ole32.CoInitialize, CoUninitialize=ole32.CoUninitialize, CoTaskMemFree=free
    )
    fake_shell32 = SimpleNamespace(
        SHParseDisplayName=shell32.SHParseDisplayName, SHOpenFolderAndSelectItems=select
    )
    monkeypatch.setattr(explorer, "_libraries", lambda: (fake_ole32, fake_shell32))
    if result < 0:
        with pytest.raises(DiskError, match="não conseguiu"):
            explorer.reveal(path)
    else:
        explorer.reveal(path)
    assert selected == [(path, 0)] and len(freed) == 1 and freed[0]
