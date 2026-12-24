"""Fluxo completo com o motor falso. A maior parte roda no próprio teste, sem ffmpeg nem processo.

``CHOSEN`` é sempre trocado: a escolha do modelo não pode mudar nenhum destes casos.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import wave
from dataclasses import replace

import numpy as np
import pytest

from featherbox_kit import media
from featherbox_kit.download import ModelFile
from featherbox_kit.processes import ProcessCancelled, ProcessError

from .. import audio, catalog, logic, worker
from ..blocks import count
from ..engine import RATE
from . import fake_engine

try:
    TOOLS = media.find_tools()
except media.MediaError:
    TOOLS = None
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")

DATA = b"modelo de mentira"
MODEL = catalog.Model(
    id="teste",
    title="Modelo de teste",
    folder="modelo_teste",
    repository="conta/teste",
    revision="0" * 40,
    file=ModelFile("pequeno.onnx", len(DATA), hashlib.sha256(DATA).hexdigest()),
    license_note="Licença de teste.",
    data_note="Sem dados de treino.",
    quality_note="Só para testes.",
    memory_limit=1024**3,
    load=fake_engine.load_half,
)
NOTE = "Aviso da leitura."
REAL_RUN_PROCESS = logic.run_process


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "CHOSEN", MODEL)
    monkeypatch.setattr(catalog, "download", lambda *_: pytest.fail("baixou sem pedido"))
    for name in ("LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "dados"))


@pytest.fixture
def models(tmp_path):
    folder = tmp_path / "modelos"
    (folder / MODEL.folder).mkdir(parents=True)
    (folder / MODEL.folder / MODEL.file.name).write_bytes(DATA)
    return folder


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "trabalho"
    folder.mkdir()
    return folder


@pytest.fixture
def source(tmp_path):
    """Um segundo de ruído estéreo, em WAV de 16 bits."""
    path = tmp_path / "Canção.wav"
    noise = np.random.default_rng(7).uniform(-0.8, 0.8, (RATE, 2))
    with wave.open(str(path), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((noise * 32_767).astype("<i2").tobytes())
    return path


@pytest.fixture
def inline(monkeypatch):
    """Separa no próprio teste, com as mensagens e o cancelamento de ``run_process``."""
    monkeypatch.setattr(worker, "_prepare_process", lambda _limit, _threads: None)

    def run(target, task, *, on_message, cancel=None, name):
        class Messages:
            def put(self, message):
                if cancel is not None and cancel.is_set():
                    raise KeyboardInterrupt  # como o fim à força: ninguém o trata lá dentro
                kind, value = message
                if kind == "error":
                    raise ProcessError(value)
                if kind != "done":
                    on_message(kind, value)

        try:
            target(Messages(), task)
        except KeyboardInterrupt:
            raise ProcessCancelled(name) from None

    monkeypatch.setattr(logic, "run_process", run)


@pytest.fixture
def no_ffmpeg(monkeypatch, inline):
    """A leitura sem o ffmpeg: o WAV de teste já está no formato certo."""

    def extract(source, folder, *, start, seconds, on_progress, cancel, track):
        with wave.open(str(source)) as file:
            data = np.frombuffer(file.readframes(file.getnframes()), "<i2") / 32_768
        path = folder / "musica-00000000.f32"
        data.astype("<f4").tofile(path)
        on_progress(1.0)
        info = media.Info(source, "wav", 0.0, len(data) / 2 / RATE, source.stat().st_size, ())
        return audio.Song(path, len(data) // 2, info, False, (NOTE,), seconds is not None)

    monkeypatch.setattr(audio, "extract", extract)


def raw(path):
    return np.fromfile(path, "<f4").reshape(-1, 2)


class Watched(logic.Status):
    """Guarda cada mudança e, na etapa pedida, aciona o cancelamento."""

    def __init__(self, cancel_at=None):
        super().__init__()
        self.cancel, self.seen, self._cancel_at = threading.Event(), [], cancel_at

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if name == "fraction" and hasattr(self, "_cancel_at"):
            self.seen.append((self.stage, value))
            if self.stage == self._cancel_at:
                self.cancel.set()


# -- separação --
def test_half_of_the_volume_is_the_voice(no_ffmpeg, source, work, models):
    status = Watched()
    result = logic.separate(source, work, models_dir=models, status=status)
    assert result.vocals.parent == work and result.seconds > 0
    np.testing.assert_allclose(raw(result.vocals), raw(result.song.path) / 2, rtol=0, atol=1e-6)
    stages = list(dict.fromkeys(stage for stage, _ in status.seen))
    assert stages == ["Lendo a música", "Abrindo o modelo", "Separando a voz"]
    assert status.block == status.blocks == count(RATE, fake_engine.LAYOUT)
    assert status.seen[-1] == ("Separando a voz", 1.0)


def test_estimates_count_blocks(monkeypatch, no_ffmpeg, source, work, models):
    """Com um relógio que anda 3 s por bloco, o tempo restante aparece no segundo e zera no fim."""
    clock, remaining = [0.0], []
    monkeypatch.setattr(logic.time, "perf_counter", lambda: clock[0])

    class Timed(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "fraction" and self.stage == "Separando a voz":
                clock[0] += 3
            if name == "remaining" and value is not None:
                remaining.append((self.block, value))

    result = logic.separate(source, work, models_dir=models, status=Timed())
    total = count(RATE, fake_engine.LAYOUT)
    # O relógio anda também no aviso de zero blocos: por isso a média não é 3 exatos.
    per_block = result.block_seconds
    assert [block for block, _ in remaining] == list(range(2, total + 1))
    assert all(value >= 0 for _, value in remaining) and remaining[-1][1] == 0
    assert logic.estimate(result, 1) == pytest.approx(per_block * total)
    minute = logic.estimate(result, 60)
    assert minute == pytest.approx(per_block * count(60 * RATE, fake_engine.LAYOUT))
    assert minute < 60 * logic.estimate(result, 1)  # as pontas só contam uma vez


@needs_ffmpeg
def test_real_reading_and_real_process(source, work, models):
    before = source.read_bytes()
    result = logic.separate(source, work, models_dir=models, start=0.25, seconds=0.5, threads=1)
    assert result.song.excerpt and result.song.samples == RATE // 2
    np.testing.assert_allclose(raw(result.vocals), raw(result.song.path) / 2, rtol=0, atol=1e-6)
    assert source.read_bytes() == before
    assert result.layout == fake_engine.LAYOUT and 0 < result.block_seconds < result.seconds


def test_three_things_that_may_be_missing(monkeypatch, source, work, models, tmp_path):
    def message(**options):
        with pytest.raises(logic.SeparationError) as caught:
            logic.separate(source, work, **options)
        assert list(work.iterdir()) == []
        return str(caught.value)

    monkeypatch.setattr(media, "find_program", lambda *_: None)
    no_ffmpeg = message(models_dir=models)
    no_file = message(models_dir=tmp_path / "vazia")
    monkeypatch.setattr(catalog, "CHOSEN", None)
    not_chosen = message(models_dir=models)
    assert "ffmpeg" in no_ffmpeg
    assert no_file == logic.NOT_DOWNLOADED
    assert not_chosen == logic.NOT_CHOSEN


@pytest.mark.parametrize("stage", ["Lendo a música", "Abrindo o modelo", "Separando a voz"])
def test_cancel_leaves_nothing(no_ffmpeg, source, work, models, stage):
    status = Watched(cancel_at=stage)
    with pytest.raises(logic.Cancelled):
        logic.separate(source, work, models_dir=models, status=status, cancel=status.cancel)
    assert list(work.iterdir()) == []


@needs_ffmpeg
def test_cancel_in_the_real_reading(source, work, models):
    status = Watched(cancel_at="Lendo a música")
    with pytest.raises(logic.Cancelled):
        logic.separate(source, work, models_dir=models, status=status, cancel=status.cancel)
    assert list(work.iterdir()) == []


def test_engine_failure_leaves_nothing(no_ffmpeg, source, work, models):
    model = replace(MODEL, load=fake_engine.load_failing)
    with pytest.raises(logic.SeparationError, match="de propósito"):
        logic.separate(source, work, model=model, models_dir=models)
    assert list(work.iterdir()) == []


def dies(_messages, task):
    """Grava metade da voz e morre sem avisar, como numa falta de memória."""
    task["destination"].write_bytes(bytes(1_000))
    os._exit(3)


def test_dead_process_leaves_nothing(monkeypatch, no_ffmpeg, source, work, models):
    monkeypatch.setattr(logic, "run_process", REAL_RUN_PROCESS)
    with pytest.raises(logic.SeparationError, match="encerrou sem resposta"):
        logic.separate(source, work, models_dir=models, target=dies)
    assert list(work.iterdir()) == []


def test_models_folder(tmp_path, monkeypatch):
    env = {"LOCALAPPDATA": str(tmp_path)}
    app = tmp_path / "Featherbox" / "models" / "separar_voz"
    own = tmp_path / "separar_voz" / "modelos"
    assert logic.default_models_dir(env) == own
    app.mkdir(parents=True)
    assert logic.default_models_dir(env) == app
    (own / MODEL.folder).mkdir(parents=True)
    (own / MODEL.folder / MODEL.file.name).write_bytes(DATA)
    assert logic.default_models_dir(env) == own  # onde o modelo já está
    monkeypatch.setattr(catalog, "CHOSEN", None)
    assert logic.default_models_dir(env) == app


# -- pasta de trabalho --
@pytest.mark.parametrize("error", [None, ValueError, KeyboardInterrupt])
def test_workspace_is_always_removed(tmp_path, error):
    try:
        with logic.workspace(tmp_path) as folder:
            (folder / "qualquer coisa").write_bytes(b"x")
            if error:
                raise error
    except (ValueError, KeyboardInterrupt):
        pass
    assert list(tmp_path.iterdir()) == []


def test_leftovers_of_a_killed_program(tmp_path):
    """Enquanto o outro programa vive, a pasta dele fica; morto sem aviso, ela sai."""
    code = (
        f"import os, sys, pathlib\nfrom {logic.__name__} import workspace\n"
        "with workspace(pathlib.Path(sys.argv[1])) as folder:\n"
        "    (folder / 'musica-0123abcd.f32').write_bytes(b'x')\n"
        "    print(folder.name, flush=True)\n"
        "    sys.stdin.read()\n"
        "    os._exit(1)\n"  # sem passar por nenhuma limpeza
    )
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
    with subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    ) as other:
        folder = tmp_path / other.stdout.readline().strip()
        with logic.workspace(tmp_path):
            assert (folder / "musica-0123abcd.f32").is_file()
        other.communicate(timeout=20)
    assert (folder / "musica-0123abcd.f32").is_file()
    with logic.workspace(tmp_path) as new:
        assert [path for path in tmp_path.iterdir() if path.is_dir()] == [new]
    assert list(tmp_path.iterdir()) == []


def test_only_our_leftovers_are_removed(tmp_path):
    mixed = tmp_path / f"separar_voz-{'a' * 16}"
    others = [tmp_path / "separar_voz-notas", tmp_path / f"outra-{'b' * 16}"]
    for folder in (mixed, *others):
        folder.mkdir()
        (folder / "voz-0123abcd.f32").write_bytes(b"x")
    (mixed / "minhas notas.txt").write_text("importante")
    with logic.workspace(tmp_path):
        pass
    assert [path.name for path in mixed.iterdir()] == ["minhas notas.txt"]
    assert all((folder / "voz-0123abcd.f32").is_file() for folder in others)


def test_workspace_that_cannot_be_created(tmp_path):
    with pytest.raises(logic.SeparationError, match="pasta temporária"):
        with logic.workspace(tmp_path / "não existe"):
            pytest.fail("entrou")


# -- gravação --
@pytest.fixture
def result(no_ffmpeg, source, work, models):
    return logic.separate(source, work, models_dir=models)


@pytest.fixture
def outputs(tmp_path):
    folder = tmp_path / "saída"
    folder.mkdir()
    return folder / "a - voz.wav", folder / "a - instrumental.wav"


@pytest.fixture
def fake_save(monkeypatch):
    """Gravação sem o ffmpeg, para os casos que só dependem da publicação."""

    def save(_song, _vocals, voice, rest, _format, *, on_progress, **_options):
        voice.write_bytes(b"voz")
        rest.write_bytes(b"instrumental")
        on_progress(1.0)
        return ("Aviso da gravação.",)

    monkeypatch.setattr(audio, "save", save)


def pcm(path):
    with wave.open(str(path)) as file:
        assert (file.getnchannels(), file.getframerate(), file.getsampwidth()) == (2, RATE, 3)
        data = np.frombuffer(file.readframes(file.getnframes()), np.uint8).reshape(-1, 3)
    # Os 24 bits vão para a parte alta de um inteiro de 32.
    wide = np.pad(data, ((0, 0), (1, 0))).copy().view("<i4")
    return wide.reshape(-1, 2) / 2**31


def names(folder):
    return sorted(path.name for path in folder.iterdir())


@needs_ffmpeg
def test_both_tracks_are_equal_with_half_of_the_volume(result, outputs, source):
    before, status = source.read_bytes(), Watched()
    saved = logic.save(result, *outputs, status=status)
    assert (saved.vocals, saved.instrumental) == outputs
    half = raw(result.song.path) / 2
    for track in outputs:
        np.testing.assert_allclose(pcm(track), half, rtol=0, atol=1e-6)
    assert names(outputs[0].parent) == sorted(path.name for path in outputs)
    assert status.seen[-1] == ("Gravando as duas faixas", 1.0)
    assert source.read_bytes() == before


@needs_ffmpeg
def test_cancel_while_saving_publishes_nothing(result, outputs, work):
    before, status = names(work), Watched(cancel_at="Gravando as duas faixas")
    with pytest.raises(logic.Cancelled):
        logic.save(result, *outputs, status=status, cancel=status.cancel)
    assert (names(outputs[0].parent), names(work)) == ([], before)


def test_late_cancel_publishes_nothing(result, outputs, fake_save):
    status = Watched(cancel_at="Gravando as duas faixas")
    with pytest.raises(logic.Cancelled):
        logic.save(result, *outputs, status=status, cancel=status.cancel)
    assert names(outputs[0].parent) == []


def test_notes_of_reading_and_saving_come_together(result, outputs, fake_save):
    assert logic.save(result, *outputs).notes == (NOTE, "Aviso da gravação.")


def test_excerpt_is_only_saved_when_asked(result, outputs):
    excerpt = replace(result, song=replace(result.song, excerpt=True))
    with pytest.raises(logic.SeparationError, match="só um trecho"):
        logic.save(excerpt, *outputs)
    assert names(outputs[0].parent) == []


@pytest.mark.parametrize("late", [0, 1])
def test_destination_created_during_the_work(monkeypatch, result, outputs, fake_save, late):
    """A voz sai primeiro: se o instrumental falhar depois, ela fica e o erro diz isso."""
    real = audio.save

    def save(*arguments, **options):
        outputs[late].write_bytes(b"de outro programa")
        return real(*arguments, **options)

    monkeypatch.setattr(audio, "save", save)
    with pytest.raises(logic.SeparationError) as caught:
        logic.save(result, *outputs)
    assert outputs[late].read_bytes() == b"de outro programa"
    assert "já existe e não foi trocado" in str(caught.value)
    if late:
        assert "A voz foi salva em a - voz.wav, mas o instrumental não" in str(caught.value)
        assert outputs[0].read_bytes() == b"voz"
        assert len(names(outputs[0].parent)) == 2
    else:
        assert str(caught.value).startswith("Nenhuma faixa foi salva")
        assert names(outputs[0].parent) == ["a - voz.wav"]


def test_existing_track_is_only_replaced_when_asked(result, outputs, fake_save):
    outputs[1].write_bytes(b"antigo")
    with pytest.raises(logic.SeparationError, match="Nenhuma faixa foi salva: a - instrumental"):
        logic.save(result, *outputs)
    assert (outputs[1].read_bytes(), outputs[0].exists()) == (b"antigo", False)
    logic.save(result, *outputs, replace=True)
    assert [path.read_bytes() for path in outputs] == [b"voz", b"instrumental"]


def test_original_is_never_replaced(result, outputs, fake_save, source):
    before = source.read_bytes()
    for pair in ((source, outputs[1]), (outputs[0], source)):
        with pytest.raises(logic.SeparationError, match="original nunca é alterado"):
            logic.save(result, *pair, replace=True)
    with pytest.raises(logic.SeparationError, match="nomes diferentes"):
        logic.save(result, outputs[0], outputs[0], replace=True)
    assert source.read_bytes() == before and names(outputs[0].parent) == []


def test_missing_destination_folder(result, tmp_path, fake_save):
    folder = tmp_path / "não existe"
    with pytest.raises(logic.SeparationError, match="a pasta de destino não existe"):
        logic.save(result, folder / "v.wav", folder / "i.wav")


def test_each_sample_has_a_new_name(result, work):
    first, second = (logic.sample(result, "voz", seconds=0.5) for _ in range(2))
    assert first != second and first.read_bytes() == second.read_bytes()
    assert {first.parent, second.parent} == {work}
    with pytest.raises(logic.SeparationError, match="depois do final"):
        logic.sample(result, "voz", start=5)


def test_files_of_the_tool_are_recognized_as_leftovers(result, work, tmp_path):
    """Tudo o que a ferramenta deixa na pasta de trabalho sai na limpeza seguinte."""
    logic.sample(result, "musica", seconds=0.1)
    work.rename(tmp_path / f"separar_voz-{'c' * 16}")
    before = {path.name for path in tmp_path.iterdir()}
    with logic.workspace(tmp_path):
        pass
    assert before - {path.name for path in tmp_path.iterdir()} == {f"separar_voz-{'c' * 16}"}
