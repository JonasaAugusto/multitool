import _thread
import multiprocessing
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from featherbox_kit import programs

from .. import cli, logic
from .test_logic import image
from .test_media import media_file, needs_ffmpeg

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run_process(*args):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        capture_output=True,
        cwd=ROOT,
        timeout=90,
    )


def test_converts_in_a_real_process(tmp_path):
    source, target = image(tmp_path / "foto.png"), tmp_path / "saída.pdf"
    done = run_process(source, "--para", "PDF", "--saida", target)
    assert done.returncode == 0, done.stderr
    assert target.read_bytes().startswith(b"%PDF") and done.stdout == b""
    message = done.stderr.decode("utf-8")
    assert f"Salvo em {target}" in message and "foto.png" in message and "→" in message
    assert sorted(p.name for p in tmp_path.iterdir()) == ["foto.png", "saída.pdf"]


def test_result_on_standard_output(tmp_path):
    source = tmp_path / "nota.md"
    source.write_text("# Título\n\nTexto com **ação**.\n", "utf-8")
    done = run_process(source, "--para", "txt")
    assert done.returncode == 0, done.stderr
    assert "Texto com ação." in done.stdout.decode("utf-8") and b"nota.md" in done.stderr


def test_options_reach_the_job(tmp_path, monkeypatch):
    jobs = []

    def fake(job, folder, **options):
        jobs.append(job)
        path = folder / f"s.{job.target}"
        path.write_bytes(b"1")
        return logic.Outcome(path, path.name, 2, 1)

    monkeypatch.setattr(logic, "run", fake)
    source, target = image(tmp_path / "a.png"), tmp_path / "s.png"
    options = "--compactar --qualidade baixa --lado-maximo 320 --separar".split()
    assert cli.main([str(source), *options, "--saida", str(target)]) == 0
    assert jobs == [
        logic.Job((source,), "png", mode="compactar", quality="baixa", max_side=320, merge=False)
    ]


def test_images_become_one_pdf_or_a_zip(tmp_path):
    sources = [str(image(tmp_path / name)) for name in ("a.png", "b.png")]
    one, many = tmp_path / "s.pdf", tmp_path / "s.zip"
    assert cli.main([*sources, "--para", "pdf", "--saida", str(one)]) == 0
    assert one.read_bytes().startswith(b"%PDF")
    assert cli.main([*sources, "--para", "pdf", "--separar", "--saida", str(many)]) == 0
    assert sorted(zipfile.ZipFile(many).namelist()) == ["a.pdf", "b.pdf"]


def test_output_name_must_match_the_result(tmp_path, capsys):
    sources = [str(image(tmp_path / name)) for name in ("a.png", "b.png")]
    wrong = tmp_path / "s.jpg"
    assert cli.main([*sources, "--para", "jpg", "--saida", str(wrong)]) == 1
    assert "use --saida s.zip" in capsys.readouterr().err
    assert cli.main([sources[0], "--para", "pdf", "--saida", str(wrong)]) == 1
    assert "use --saida s.pdf" in capsys.readouterr().err
    pages = tmp_path / "s.pdf"
    assert cli.main([*sources, "--para", "pdf", "--saida", str(pages)]) == 0
    assert cli.main([str(pages), "--para", "jpg", "--saida", str(wrong)]) == 1
    assert "use --saida s.zip" in capsys.readouterr().err
    assert not wrong.exists()


def test_formats_list(capsys):
    assert cli.main(["--formatos"]) == 0
    listed = capsys.readouterr().out.splitlines()
    assert "pdf: txt, md, docx, png, jpg" in listed
    assert any(line.startswith("mp4: ") and "mp3" in line for line in listed)
    assert cli.main(["--formatos", "--compactar"]) == 0
    assert "txt: zip" in capsys.readouterr().out.splitlines()


def test_existing_file_needs_permission(tmp_path, capsys):
    source, target = image(tmp_path / "a.png"), tmp_path / "s.jpg"
    target.write_text("meu")
    args = [str(source), "--para", "jpeg", "--saida", str(target)]
    assert cli.main(args) == 1
    assert target.read_text() == "meu" and "--substituir" in capsys.readouterr().err
    assert cli.main([*args, "--substituir"]) == 0
    assert target.read_bytes().startswith(b"\xff\xd8")


def test_expected_errors(tmp_path):
    broken, target = tmp_path / "x.png", tmp_path / "s.jpg"
    broken.write_bytes(b"lixo")
    for source in (broken, tmp_path / "nao.png"):
        done = run_process(source, "--para", "jpg", "--saida", target)
        message = done.stderr.decode("utf-8")
        assert done.returncode == 1 and done.stdout == b""
        assert "Erro: " in message and "Traceback" not in message
    assert not target.exists()


@pytest.mark.parametrize("args", [[], ["a.png"], ["a.png", "--para", "xyz"]])
def test_wrong_usage(args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2


def test_terminal_requires_an_output_file(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit) as stop:
        cli.main(["a.png", "--para", "jpg"])
    assert stop.value.code == 2 and "--saida" in capsys.readouterr().err


@needs_ffmpeg
def test_audio_with_progress(tmp_path):
    source = media_file(tmp_path / "tom.wav", video=False)
    target = tmp_path / "tom.mp3"
    done = run_process(source, "--para", "mp3", "--saida", target)
    assert done.returncode == 0, done.stderr
    assert target.stat().st_size > 0 and b"tom.wav 100%" in done.stderr


@needs_ffmpeg
def test_ctrl_c_ends_ffmpeg_and_leaves_nothing(tmp_path, monkeypatch, capsys):
    source = media_file(tmp_path / "v.mkv", video=True, seconds=20)
    temporary = tmp_path / "temporários"
    temporary.mkdir()
    monkeypatch.setattr(cli.tempfile, "tempdir", str(temporary))
    opened = []
    popen = programs.subprocess.Popen

    def record(command, **options):
        process = popen(command, **options)
        if "-progress" in command:  # o ffmpeg abriu: é a hora do Ctrl+C
            _thread.interrupt_main()
        opened.append(process)
        return process

    monkeypatch.setattr(programs.subprocess, "Popen", record)
    target = tmp_path / "s.webm"
    assert cli.main([str(source), "--para", "webm", "--saida", str(target)]) == 1
    assert "cancelado" in capsys.readouterr().err
    assert len(opened) > 1 and all(process.poll() is not None for process in opened)
    assert not multiprocessing.active_children()
    assert os.listdir(temporary) == [] and sorted(os.listdir(tmp_path)) == ["temporários", "v.mkv"]
