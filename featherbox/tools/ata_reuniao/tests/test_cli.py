"""Linha de comando, sem modelo de verdade, sem rede e sem as pastas do usuário."""

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from featherbox_kit import media

from .. import audio, cli, transcript
from . import test_audio as fakes
from .test_audio import models, recording, source  # noqa: F401  (fixtures)

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
TRANSCRIBE = audio.transcribe
VTT = """WEBVTT

00:00:01.500 --> 00:00:03.000
<v Ana>Bom dia.

00:01:00.000 --> 00:01:02.000
Ação.
"""
EDITABLE = "[00:00:00] Bom dia.\n[00:00:04] Vamos começar.\n[00:00:12] Primeiro item.\n"
ONLY = "--so-transcricao"


def use(monkeypatch, target):
    def transcribe(*args, **options):
        return TRANSCRIBE(*args, **options, target=target)

    monkeypatch.setattr(cli.audio, "transcribe", transcribe)


@pytest.fixture
def machine(models, recording, source, monkeypatch):  # noqa: F811
    """Computador com o modelo comum e uma gravação que rende três falas."""
    use(monkeypatch, fakes.talking)
    return str(source)


@pytest.fixture
def without_model(machine, models):  # noqa: F811
    folder = models.parent / "transcricao" / "large-v3"
    (folder / "model.bin").unlink()
    return folder


def test_help_is_light_and_app_free():
    code = (
        "import sys, importlib\n"
        f"cli = importlib.import_module({cli.__name__!r})\n"
        "try:\n    cli.main(['--help'])\nexcept SystemExit as end:\n    assert end.code == 0\n"
        "heavy = ('numpy', 'ctranslate2', 'tokenizers', 'httpx', 'PySide6', 'featherbox.core')\n"
        "sys.exit(str([m for m in heavy if m in sys.modules] or '') or 0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "--so-transcricao" in done.stdout.decode()


def test_ready_transcript_needs_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.audio, "transcribe", lambda *a, **k: pytest.fail("não é gravação"))
    file = tmp_path / "reunião.vtt"
    file.write_text(VTT, "utf-8")
    assert cli.main([str(file), ONLY]) == 0
    out = capsys.readouterr().out
    assert out == "[00:00:01 | Ana] Bom dia.\n[00:01:00] Ação.\n"
    assert [line.text for line in transcript.from_editable(out).lines] == ["Bom dia.", "Ação."]


def test_warnings_go_to_stderr(tmp_path, capsys):
    file = tmp_path / "a.vtt"
    file.write_text(VTT.replace("WEBVTT\n", "WEBVTT\n\nNOTE nada\n"), "utf-8")
    assert cli.main([str(file), ONLY]) == 0
    out, err = capsys.readouterr()
    assert "Aviso: Comentários" in err and "Aviso" not in out


def test_bad_text_file(tmp_path, capsys):
    file = tmp_path / "a.txt"
    file.write_bytes(b"\x00\x01" * 50)
    assert cli.main([str(file), ONLY]) == 1
    assert "não parece ser texto" in capsys.readouterr().err


def test_recording_goes_to_stdout_with_progress(machine, capsys):
    assert cli.main([machine, ONLY]) == 0
    out, err = capsys.readouterr()
    assert out == EDITABLE and "Conferindo" in err


def test_saves_and_protects_files(machine, tmp_path, capsys):
    target = tmp_path / "ata.txt"
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 0
    assert target.read_text("utf-8") == EDITABLE and capsys.readouterr().out == ""
    target.write_text("meu", "utf-8")
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_text("utf-8") == "meu"
    assert cli.main([machine, ONLY, "--saida", machine, "--substituir"]) == 1
    assert Path(machine).read_bytes() == b"x"


def test_text_is_not_lost_if_saving_fails(machine, tmp_path, monkeypatch, capsys):
    def full(*args):
        raise OSError(28, "disco cheio")

    monkeypatch.setattr(cli.cli, "write_output", full)
    assert cli.main([machine, ONLY, "--saida", str(tmp_path / "a.txt")]) == 1
    out, err = capsys.readouterr()
    assert out == EDITABLE and "disco cheio" in err


def test_incomplete_is_saved_and_fails(
    machine,
    recording,  # noqa: F811
    tmp_path,
    monkeypatch,
    capsys,
):
    recording(duration=3600.0)
    use(monkeypatch, fakes.fails_after_forty)
    target = tmp_path / "parcial.txt"
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 1
    assert len(target.read_text("utf-8").splitlines()) == 40
    assert "Transcrição incompleta: vai só até 00:06:39 de 01:00:00" in capsys.readouterr().err


@pytest.mark.parametrize("target", [fakes.sleeps_after_forty, fakes.sleeps])
def test_ctrl_c_keeps_what_was_done(machine, monkeypatch, capsys, target):
    expected = 40 if target is fakes.sleeps_after_forty else 0

    def transcribe(*args, status, **options):
        def watch():
            pause = threading.Event()
            while status.stage != "Transcrevendo…" or len(status.segments) < expected:
                pause.wait(0.05)
            status.stage = "Pronto para interromper"

        threading.Thread(target=watch, daemon=True).start()
        return TRANSCRIBE(*args, status=status, **options, target=target)

    def interrupted(text, **options):
        if "interromper" in text:
            assert fakes.multiprocessing.active_children()
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.audio, "transcribe", transcribe)
    monkeypatch.setattr(cli.cli, "print", interrupted, raising=False)
    assert cli.main([machine, ONLY]) == 1
    out, err = capsys.readouterr()
    assert not fakes.multiprocessing.active_children()
    assert len(out.splitlines()) == expected
    assert ("incompleta" in err) is bool(expected)


def test_without_model_nothing_is_downloaded(machine, without_model, monkeypatch, capsys):
    monkeypatch.setattr(cli.model, "download", lambda *a: pytest.fail("baixou sem pedir"))
    assert cli.main([machine, ONLY]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    for text in ("5 B", "MIT", "--baixar-modelo"):
        assert text in err


def test_downloads_only_when_asked(machine, without_model, monkeypatch, capsys):
    calls = []

    def download(folder, progress, cancel):
        calls.append(folder)
        (folder / "model.bin").write_bytes(b"xxx")

    monkeypatch.setattr(cli.model, "download", download)
    models_dir = ["--modelos", str(without_model.parent.parent / "ata_reuniao")]
    assert cli.main([machine, ONLY, "--baixar-modelo", *models_dir]) == 0
    out, err = capsys.readouterr()
    assert calls == [without_model] and out == EDITABLE and cli.model.REPOSITORY in err
    assert cli.main(["--baixar-modelo"]) == 0  # sem --modelos, acha a pasta comum
    assert len(calls) == 1 and "já está" in capsys.readouterr().err


def test_bad_recording_is_refused_before_the_download(
    machine,
    without_model,
    recording,  # noqa: F811
    monkeypatch,
    capsys,
):
    recording(kinds=("video",))
    monkeypatch.setattr(cli.model, "download", lambda *a: pytest.fail("baixou à toa"))
    assert cli.main([machine, ONLY, "--baixar-modelo"]) == 1
    assert "faixa de áudio" in capsys.readouterr().err


def test_missing_file_or_ffmpeg(machine, tmp_path, monkeypatch, capsys):
    assert cli.main([str(tmp_path / "nada.mp3"), ONLY]) == 1
    assert "não existe" in capsys.readouterr().err
    monkeypatch.setattr(media, "find_tools", fakes.FIND_TOOLS)
    monkeypatch.setattr(media, "find_program", lambda name: None)
    assert cli.main([machine, ONLY]) == 1
    assert media.INSTALL_FFMPEG in capsys.readouterr().err


def test_wrong_use(machine):
    for args in ([], [machine], [machine, ONLY, "--idioma", "xx"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(args)
        assert stop.value.code == 2
