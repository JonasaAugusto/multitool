"""Áudio e vídeo pelo kit, com o ffmpeg de verdade e mídia curta gerada na hora."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from featherbox_kit import media
from featherbox_kit.programs import find_program

HAS_FFMPEG = bool(find_program("ffmpeg") and find_program("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg não instalado")
EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture
def tools():
    return media.find_tools()


# -- programas ----------------------------------------------------------------
@pytest.fixture
def install(tmp_path, monkeypatch):
    """Cria programas de mentira; só as pastas deles ficam no PATH."""
    folders: list[str] = []
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "vazio"))
    monkeypatch.setenv("PATH", "")

    def create(folder: str, *names: str) -> Path:
        path = tmp_path / folder
        path.mkdir(exist_ok=True)
        for name in names:
            (path / name).touch(mode=0o755)
        if str(path) not in folders:
            folders.append(str(path))
        monkeypatch.setenv("PATH", os.pathsep.join(folders))
        return path

    return create


def test_prefers_the_ffprobe_beside_ffmpeg(install):
    install("antigo", f"ffprobe{EXE}")
    folder = install("novo", f"ffmpeg{EXE}", f"ffprobe{EXE}")
    assert Path(media.find_tools().ffprobe).parent == folder


def test_finds_ffprobe_in_another_folder(install):
    install("um", f"ffmpeg{EXE}")
    folder = install("dois", f"ffprobe{EXE}")
    assert Path(media.find_tools().ffprobe).parent == folder


@pytest.mark.parametrize(
    "names",
    [
        (),
        (f"ffmpeg{EXE}",),
        (f"ffprobe{EXE}",),
        pytest.param(
            ("ffmpeg.cmd", "ffprobe.cmd"),
            marks=pytest.mark.skipif(os.name != "nt", reason="scripts .cmd são do Windows"),
        ),
    ],
)
def test_missing_program_says_how_to_install(install, names):
    install("pasta", *names)
    with pytest.raises(media.MediaError, match=media.INSTALL_FFMPEG):
        media.find_tools()


@needs_ffmpeg
def test_has_filter(tools):
    assert media.has_filter(tools, "scale")
    assert not media.has_filter(tools, "filtro_que_nao_existe")
