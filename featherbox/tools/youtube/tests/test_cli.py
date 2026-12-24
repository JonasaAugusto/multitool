"""Sem internet: cliente falso ou servidor local, os mesmos dos testes de lógica."""

import _thread
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .. import cli, logic
from .test_logic import URL, fake_client_fixture, local_video_fixture  # noqa: F401

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "músicas"
    path.mkdir()
    return path


def test_never_overwrites(folder, fake_client, capsys):
    args = [URL, "--audio", "--saida-pasta", str(folder)]
    assert cli.main(args) == 0
    out, err = capsys.readouterr()
    assert out.strip() == str(folder / "Título teste.mp3") and "Canal · 1:15" in err
    assert cli.main(args) == 0
    names = ["Título teste (2).mp3", "Título teste.mp3"]
    assert sorted(os.listdir(folder)) == names


def test_name_taken_during_the_copy(folder, fake_client, monkeypatch):
    copy = cli.shutil.copyfile

    def slow_copy(source, target):
        copy(source, target)
        (folder / "Título teste.mp4").touch()  # outro programa chegou antes

    monkeypatch.setattr(cli.shutil, "copyfile", slow_copy)
    assert cli.main([URL, "--saida-pasta", str(folder)]) == 0
    assert (folder / "Título teste.mp4").read_bytes() == b""
    assert (folder / "Título teste (2).mp4").read_bytes() == b"conteudo"


def test_quality_reaches_the_client(folder, fake_client):
    assert cli.main([URL, "--qualidade", "720", "--saida-pasta", str(folder)]) == 0
    assert fake_client.settings["format_sort"][0] == "res:720"


def test_original_sound(folder, fake_client, capsys):
    assert cli.main([URL, "--som-original", "--saida-pasta", str(folder)]) == 0
    out, err = capsys.readouterr()
    assert out == f"{folder / 'Título teste.webm'}\n" and "Canal · 1:15" in err
    assert os.listdir(folder) == ["Título teste.webm"]


def test_default_is_the_current_folder(folder, fake_client, monkeypatch):
    monkeypatch.chdir(folder)
    assert cli.main([URL]) == 0
    assert os.listdir(folder) == ["Título teste.mp4"]


def test_invalid_link_does_not_import_yt_dlp():
    code = (
        f"import sys; from {PACKAGE} import cli; code = cli.main(['https://example.com/x']); "
        "print(code, 'yt_dlp' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, timeout=60)
    assert done.stdout.split() == [b"1", b"False"]
    message = done.stderr.decode("utf-8")
    assert message.startswith("Erro: Só aceito links") and "Traceback" not in message


def test_expected_errors(folder, fake_client, monkeypatch, capsys):
    assert cli.main([URL, "--saida-pasta", str(folder / "nao")]) == 1
    assert "não existe" in capsys.readouterr().err
    assert fake_client.settings is None  # recusado antes de consultar o vídeo
    fake_client.error = RuntimeError("ERROR: Private video")
    assert cli.main([URL, "--saida-pasta", str(folder)]) == 1
    assert "Erro: Este vídeo é privado." in capsys.readouterr().err
    monkeypatch.setattr(logic, "find_program", lambda name, env=None: None)
    assert cli.main([URL, "--saida-pasta", str(folder)]) == 1
    assert "winget install --id Gyan.FFmpeg" in capsys.readouterr().err
    assert os.listdir(folder) == []


def test_ctrl_c_leaves_nothing(tmp_path, folder, fake_client, monkeypatch, capsys):
    temporary = tmp_path / "temporários"
    temporary.mkdir()
    monkeypatch.setattr(cli.tempfile, "tempdir", str(temporary))

    def interrupted():
        _thread.interrupt_main()
        time.sleep(1)  # o programa principal percebe e pede o cancelamento

    fake_client.during = interrupted
    assert cli.main([URL, "--saida-pasta", str(folder)]) == 1
    assert "cancelado" in capsys.readouterr().err
    assert os.listdir(temporary) == [] and os.listdir(folder) == []


@pytest.mark.parametrize(
    "args",
    [
        [],
        [URL, "--qualidade", "4k"],
        [URL, "--som-original", "--audio"],
        [URL, "--som-original", "--qualidade", "720"],
        [URL, "--som-original", "--qualidade", "melhor"],
    ],
)
def test_wrong_usage(args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2


def test_real_download_from_a_local_server(folder, local_video, capsys):
    assert cli.main([URL, "--audio", "--saida-pasta", str(folder)]) == 0
    assert (folder / "clipe.mp3").stat().st_size > 1000
    assert "Finalizando" in capsys.readouterr().err


def test_real_original_sound(folder, local_video, capsys):
    assert cli.main([URL, "--som-original", "--saida-pasta", str(folder)]) == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved == folder / "clipe.mp4"
    assert saved.read_bytes() == (local_video.folder / "clipe.mp4").read_bytes()
