"""Linha de comando, sem modelo e sem rede. Só o teste do processo real precisa do ffmpeg."""

import functools
import multiprocessing
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from featherbox_kit.download import ModelFile
from featherbox_kit.transcription import system

from .. import cli, logic

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
FFMPEG = system.find_program("ffmpeg")
SEGMENTS = [(0.0, 1.0, "olá"), (1.0, 2.0, "ação")]
FILES = (ModelFile("config.json", 2, "0" * 64), ModelFile("model.bin", 3, "0" * 64))


def fake_worker(queue, options):
    queue.put(("stage", "Transcrevendo…"))
    queue.put(("progress", 0.5))
    result = {"language": options["language"] or "pt", "duration": 2.0, "device": "cpu"}
    queue.put(("done", {**result, "segments": SEGMENTS}))


def silent_worker(queue, options):
    queue.put(("done", {"segments": [], "language": "pt", "duration": 2.0, "device": "cpu"}))


def slow_worker(queue, options):
    queue.put(("stage", "Transcrevendo…"))
    time.sleep(60)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """Computador com ffmpeg e modelo de mentira, sem GPU e sem as pastas do usuário."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "dados"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(cli.model, "FILES", FILES)
    monkeypatch.setattr(cli.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(cli.system, "detect_gpu", lambda: None)
    models = tmp_path / "dados" / "Featherbox" / "models" / "transcricao"
    put_model(models)
    use_worker(monkeypatch, fake_worker)
    return models


def put_model(models: Path) -> None:
    folder = models / cli.model.FOLDER
    folder.mkdir(parents=True)
    for file in FILES:
        (folder / file.name).write_bytes(b"x" * file.size)


ORIGINAL = logic.transcribe


def use_worker(monkeypatch, target, seen=None):
    def transcribe(source, folder, **options):
        if seen is not None:
            seen.update(options, model=folder)
        return ORIGINAL(source, folder, **{**options, "target": target})

    monkeypatch.setattr(cli.logic, "transcribe", transcribe)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "reunião.wav"
    file.write_bytes(b"x")
    return str(file)


def test_help_is_light():
    code = (
        "import sys, importlib\n"
        f"cli = importlib.import_module({cli.__name__!r})\n"
        "try:\n    cli.main(['--help'])\nexcept SystemExit as end:\n    assert end.code == 0\n"
        "heavy = ('numpy', 'ctranslate2', 'tokenizers', 'httpx', 'PySide6')\n"
        "sys.exit(str([m for m in heavy if m in sys.modules] or '') or 0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "--baixar-modelo" in done.stdout.decode()


def test_transcribes_to_stdout(machine, source, capsys):
    assert cli.main([source, "--formato", "srt", "--idioma", "pt"]) == 0
    out, err = capsys.readouterr()
    assert out == logic.to_srt(SEGMENTS)
    assert "Transcrevendo" in err and "CPU" in err


def test_options_reach_the_engine(machine, source, tmp_path, monkeypatch):
    seen = {}
    use_worker(monkeypatch, fake_worker, seen)
    other = tmp_path / "outra"
    put_model(other)
    args = ["--tarefa", "traduzir", "--dispositivo", "cpu", "--modelos", str(other)]
    assert cli.main([source, *args]) == 0
    assert seen["task"] == "translate" and seen["device"] == "cpu"
    assert seen["model"] == other / "large-v3" and not seen["cpu_fallback"]


def test_saves_and_protects_existing_file(machine, source, tmp_path, capsys):
    target = tmp_path / "nova" / "fala.vtt"
    args = [source, "--formato", "vtt", "--saida", str(target)]
    assert cli.main(args) == 0
    assert target.read_text("utf-8") == logic.to_vtt(SEGMENTS)
    assert capsys.readouterr().out == ""
    target.write_text("meu", "utf-8")
    assert cli.main(args) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_text("utf-8") == "meu"
    assert cli.main([*args, "--substituir"]) == 0
    assert target.read_text("utf-8").startswith("WEBVTT")


def test_never_overwrites_the_recording(machine, source, capsys):
    assert cli.main([source, "--saida", source, "--substituir"]) == 1
    assert "gravação" in capsys.readouterr().err
    assert Path(source).read_bytes() == b"x"


def test_text_is_not_lost_if_saving_fails(machine, source, tmp_path, monkeypatch, capsys):
    def full(*args, **kwargs):
        raise OSError(28, "disco cheio")

    monkeypatch.setattr(cli, "_save", full)
    assert cli.main([source, "--saida", str(tmp_path / "a.txt")]) == 1
    out, err = capsys.readouterr()
    assert "olá" in out and "disco cheio" in err


def test_missing_file_ffmpeg_or_model(machine, source, tmp_path, monkeypatch, capsys):
    assert cli.main([str(tmp_path / "nada.mp3")]) == 1
    assert "não existe" in capsys.readouterr().err
    empty = ["--modelos", str(tmp_path / "vazia")]
    assert cli.main([source, *empty]) == 1
    assert "--baixar-modelo" in capsys.readouterr().err
    assert not (tmp_path / "vazia").exists()
    monkeypatch.setattr(cli.system, "find_program", lambda name: None)
    assert cli.main([source]) == 1
    assert system.INSTALL_FFMPEG in capsys.readouterr().err


def test_gpu_on_request_only_works_with_gpu(machine, source, capsys):
    assert cli.main([source, "--dispositivo", "cuda"]) == 1
    assert "GPU" in capsys.readouterr().err


def test_no_speech(machine, source, tmp_path, monkeypatch, capsys):
    use_worker(monkeypatch, silent_worker)
    target = tmp_path / "a.txt"
    assert cli.main([source, "--saida", str(target)]) == 1
    assert "Nenhuma fala" in capsys.readouterr().err and not target.exists()


def test_wrong_use(machine, source):
    for args in ([], [source, "--formato", "doc"], [source, "--idioma", "xx"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(args)
        assert stop.value.code == 2


def test_ctrl_c_ends_the_child_process(machine, source, monkeypatch, capsys):
    use_worker(monkeypatch, slow_worker)

    def interrupted(text, **options):
        if "Transcrevendo" in text:  # o processo filho já está rodando
            assert multiprocessing.active_children()
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.cli, "print", interrupted, raising=False)
    assert cli.main([source]) == 130
    assert not multiprocessing.active_children()
    assert capsys.readouterr().out == ""


def test_download_only_when_asked(machine, tmp_path, monkeypatch, capsys):
    calls = []

    def download(folder, progress, cancel):
        calls.append(folder)
        progress.done, progress.total, progress.stage = 3, 3, "Baixando model.bin…"
        put_model(folder.parent)
        return folder

    monkeypatch.setattr(cli.model, "download", download)
    models = tmp_path / "novos"
    assert cli.main(["--baixar-modelo", "--modelos", str(models)]) == 0
    err = capsys.readouterr().err
    assert calls == [models / "large-v3"]
    for text in (cli.model.REPOSITORY, "MIT", "5 B", str(models)):
        assert text in err
    assert cli.main(["--baixar-modelo"]) == 0  # já existe na pasta do Featherbox
    assert len(calls) == 1 and "já está" in capsys.readouterr().err


def test_interrupted_download(machine, tmp_path, monkeypatch, capsys):
    stopped = threading.Event()

    def download(folder, progress, cancel):
        progress.stage = "Baixando model.bin…"
        assert cancel.wait(30)
        stopped.set()
        raise cli.DownloadCancelled("Download interrompido.")

    def interrupted(text, **options):
        if "Baixando" in text:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.model, "download", download)
    monkeypatch.setattr(cli.cli, "print", interrupted, raising=False)
    assert cli.main(["--baixar-modelo", "--modelos", str(tmp_path / "n")]) == 130
    assert stopped.is_set()


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg não instalado")
def test_real_child_process_explains_bad_audio(machine, tmp_path, monkeypatch, capsys):
    """O processo filho de verdade importa o motor do kit, sem depender do Featherbox."""
    monkeypatch.setattr(cli.logic, "transcribe", functools.partial(ORIGINAL))
    monkeypatch.setattr(cli.system, "find_program", lambda name: FFMPEG)
    broken = tmp_path / "quebrado.mp3"
    broken.write_bytes("isto não é áudio".encode())
    assert cli.main([str(broken)]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "ffmpeg não conseguiu ler" in err
