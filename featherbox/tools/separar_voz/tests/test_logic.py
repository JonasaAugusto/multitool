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


@needs_ffmpeg
def test_real_reading_and_real_process(source, work, models):
    before = source.read_bytes()
    result = logic.separate(source, work, models_dir=models, start=0.25, seconds=0.5, threads=1)
    assert result.song.excerpt and result.song.samples == RATE // 2
    np.testing.assert_allclose(raw(result.vocals), raw(result.song.path) / 2, rtol=0, atol=1e-6)
    assert source.read_bytes() == before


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
