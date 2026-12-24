"""Linha de comando com o motor falso. Sem ffmpeg, só os casos que param antes dele rodam."""

from __future__ import annotations

import tempfile
from dataclasses import replace

import pytest

from .. import audio, catalog, cli, logic
from . import fake_engine, test_logic
from .test_logic import DATA, MODEL, names, needs_ffmpeg

isolated = test_logic.isolated  # autouse: CHOSEN trocado, sem download e sem dados do usuário
inline = test_logic.inline
models = test_logic.models
source = test_logic.source
VOICE, INSTRUMENTAL = "Canção - voz.wav", "Canção - instrumental.wav"


@pytest.fixture(autouse=True)
def nothing_left_behind(monkeypatch, tmp_path):
    work = tmp_path / "temporaria"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    yield
    assert names(work) == []


@pytest.fixture
def output(tmp_path):
    folder = tmp_path / "faixas"
    folder.mkdir()
    return folder


@pytest.fixture
def run(capsys, source, output, models):
    """Executa com a música, a pasta de saída e a de modelos; devolve código, saída e erros."""

    def execute(*options, models_dir=models):
        paths = ["--saida-pasta", output, "--modelos", models_dir]
        code = cli.main([str(part) for part in (source, *paths, *options)])
        out, err = capsys.readouterr()
        return code, out, err

    return execute


@pytest.mark.parametrize(
    "arguments, reason",
    [
        ([], "--baixar-modelo"),
        (["a.wav", "--faixa", "0"], "a partir de 1"),
        (["a.wav", "--threads", "x"], "a partir de 1"),
        (["a.wav", "--formato", "ogg"], "--formato"),
        (["a.wav", "--inicio", "abc"], "Tempo inválido"),
        (["a.wav", "--duracao", "0"], "maior que zero"),
    ],
)
def test_wrong_use(capsys, arguments, reason):
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2 and reason in capsys.readouterr().err


def test_help_tells_the_limits(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert logic.QUALITY_NOTE in text and "(padrão: wav)" in text


@needs_ffmpeg
def test_two_tracks_then_replaced(inline, run, source, output):
    before = source.read_bytes()
    code, out, err = run()
    assert code == 0, err
    assert out.splitlines() == [str(output / VOICE), str(output / INSTRUMENTAL)]
    assert names(output) == sorted((VOICE, INSTRUMENTAL))
    assert logic.QUALITY_NOTE in err and "Gravando as duas faixas 100%" in err
    assert "música inteira" not in err

    for name in (VOICE, INSTRUMENTAL):
        (output / name).write_bytes(b"antigo")
    assert run("--substituir")[0] == 0
    assert all((output / name).stat().st_size > 1_000 for name in (VOICE, INSTRUMENTAL))
    assert names(output) == sorted((VOICE, INSTRUMENTAL)) and source.read_bytes() == before


@needs_ffmpeg
def test_excerpt_says_so_in_the_names(inline, run, output):
    code, out, err = run("--inicio", "0.2", "--duracao", "0,5", "--formato", "flac")
    assert code == 0, err
    expected = ["Canção - trecho - voz.flac", "Canção - trecho - instrumental.flac"]
    assert out.splitlines() == [str(output / name) for name in expected]
    assert "Separar a música inteira levaria cerca de 1 s." in err


@pytest.mark.parametrize("name", [VOICE, INSTRUMENTAL])
def test_existing_track_is_refused_before_the_work(monkeypatch, run, output, name):
    monkeypatch.setattr(logic, "separate", lambda *_, **__: pytest.fail("separou"))
    (output / name).write_bytes(b"antigo")
    code, out, err = run()
    assert (code, out) == (1, "") and name in err and "use --substituir" in err
    assert names(output) == [name] and (output / name).read_bytes() == b"antigo"


def test_original_is_never_replaced(monkeypatch, run, source, output):
    before = source.read_bytes()
    monkeypatch.setattr(audio, "names", lambda *_, **__: (str(source), INSTRUMENTAL))
    code, _, err = run("--substituir")
    assert code == 1 and "original nunca é alterado" in err
    assert source.read_bytes() == before and names(output) == []


def test_missing_output_folder(run, output):
    output.rmdir()
    code, _, err = run()
    assert code == 1 and "não existe" in err and not output.exists()


@needs_ffmpeg
def test_without_the_model_file(run, output, tmp_path):
    code, out, err = run(models_dir=tmp_path / "vazia")
    assert (code, out) == (1, "") and names(output) == []
    notes = (MODEL.license_note, MODEL.data_note, MODEL.quality_note)
    for text in ("17 B", "--baixar-modelo", *notes):
        assert text in err


@pytest.mark.parametrize("options", [(), ("--baixar-modelo",)])
def test_without_a_chosen_model(monkeypatch, run, output, options):
    monkeypatch.setattr(catalog, "CHOSEN", None)
    code, out, err = run(*options)
    assert (code, out) == (1, "") and logic.NOT_CHOSEN in err and names(output) == []


@pytest.mark.parametrize("ready", [False, True])
def test_download_only_when_asked(monkeypatch, capsys, models, ready):
    file = models / MODEL.folder / MODEL.file.name
    if not ready:
        file.unlink()
    asked = []

    def download(model, models_dir, progress, _cancel):
        asked.append((model, models_dir))
        progress.stage, progress.done, progress.total = "Baixando", 1, 1
        file.write_bytes(DATA)

    monkeypatch.setattr(catalog, "download", download)
    assert cli.main(["--baixar-modelo", "--modelos", str(models)]) == 0
    err = capsys.readouterr().err
    assert asked == [(MODEL, models)]
    assert "Baixando 100%" in err and "conferido" in err
    assert (MODEL.license_note in err) != ready


@needs_ffmpeg
def test_engine_failure(monkeypatch, inline, run, output):
    monkeypatch.setattr(catalog, "CHOSEN", replace(MODEL, load=fake_engine.load_failing))
    code, out, err = run()
    assert (code, out) == (1, "") and "de propósito" in err and names(output) == []


@needs_ffmpeg
def test_ctrl_c(monkeypatch, run, output):
    """O Ctrl+C chega durante a separação: ela para, e a pasta temporária sai."""

    def separate(_source, folder, *, status, cancel, **_options):
        (folder / "musica-0123abcd.f32").write_bytes(b"x")
        status.start("Separando a voz")
        assert cancel.wait(10)
        raise logic.Cancelled("Operação cancelada.")

    def progress(status):
        def state():
            if status.stage:
                raise KeyboardInterrupt
            return "", 0.0

        return state

    monkeypatch.setattr(logic, "separate", separate)
    monkeypatch.setattr(cli, "_progress", progress)
    code, out, err = run()
    assert (code, out) == (130, "") and "Interrompido" in err and names(output) == []


def test_remaining_time_only_changes_the_line_at_each_tenth():
    status = logic.Status("Separando a voz", 0.21, 125.0)
    state = cli._progress(status)
    first = state()
    assert first == ("Separando a voz (faltam cerca de 3 min)", 0.21)
    status.fraction, status.remaining = 0.25, 60.0
    assert state() == (first[0], 0.25)
    status.fraction, status.remaining = 0.31, 59.2
    assert state() == ("Separando a voz (faltam cerca de 60 s)", 0.31)
    status.start("Gravando as duas faixas")
    assert state() == ("Gravando as duas faixas", 0.0)


@pytest.mark.parametrize("seconds, text", [(0.2, "1 s"), (61, "2 min"), (3_601, "1 h 1 min")])
def test_spoken_time(seconds, text):
    assert cli._spoken(seconds) == text
