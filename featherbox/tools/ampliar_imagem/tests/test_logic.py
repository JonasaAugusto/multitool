"""Ampliação completa com uma rede falsa: arquivo, limites, memória, erros e cancelamento."""

from __future__ import annotations

import errno
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from featherbox_kit import gpu
from featherbox_kit.inference import InferenceError

from .. import images, logic, model, worker
from ..logic import Cancelled, Options, Status, UpscaleError


@pytest.fixture(autouse=True)
def enough_memory(monkeypatch):
    monkeypatch.setattr(logic, "available_memory", lambda: 8_000_000_000)


@pytest.fixture
def models(tmp_path):
    """Arquivos com o tamanho dos modelos, vazios: ``locate`` os aceita, ``verify`` não."""
    folder = tmp_path / "modelos"
    for chosen in model.MODELS.values():
        (folder / chosen.folder).mkdir(parents=True)
        with (folder / chosen.folder / chosen.file.name).open("wb") as stream:
            stream.truncate(chosen.file.size)
    return folder


def repeat_network(_path, _gpu):
    return lambda piece: piece.repeat(4, 2).repeat(4, 3)


@pytest.fixture
def here(monkeypatch):
    """Roda o alvo no próprio teste: o teto de memória e o Ctrl+C não podem mudar neste processo."""
    monkeypatch.setattr(worker, "_prepare_process", lambda _memory: None)
    monkeypatch.setattr(worker.model, "verify", lambda _path, _quality: None)
    monkeypatch.setattr(worker, "_load", repeat_network)

    def run(target, task, *, on_message, cancel, name):
        messages = queue.Queue()
        target(messages, task)
        for kind, value in messages.queue:
            if kind == "done":
                return value
            if kind == "error":
                raise logic.ProcessError(value)
            on_message(kind, value)

    monkeypatch.setattr(logic, "run_process", run)
    return monkeypatch


def picture(folder, width=40, height=30, name="foto.png", channels=3):
    path = folder / name
    pixels = np.random.default_rng(5).integers(0, 256, (height, width, channels), np.uint8)
    Image.fromarray(pixels).save(path)
    return path, pixels


# -- resultado ---------------------------------------------------------------
@pytest.mark.parametrize("factor", [2, 4])
@pytest.mark.parametrize("quality", ["rapido", "maximo"])
def test_enlarges(here, tmp_path, models, factor, quality):
    source, pixels = picture(tmp_path, 700, 40)
    before = source.read_bytes()
    status = Status()
    partial = tmp_path / "parcial.png"
    result = logic.enlarge(source, partial, Options(factor, quality), models, status=status)
    assert result == logic.Result(700 * factor, 40 * factor, ())
    with Image.open(partial) as image:
        np.testing.assert_array_equal(np.asarray(image), pixels.repeat(factor, 0).repeat(factor, 1))
    assert source.read_bytes() == before
    assert status == Status("Gravando…", 1.0, 0.0)


def test_transparency_and_format(here, tmp_path, models):
    source, _ = picture(tmp_path, channels=4)
    logic.enlarge(source, tmp_path / "p.webp", Options(4), models)
    with Image.open(tmp_path / "p.webp") as image:
        assert (image.format, image.mode, image.size) == ("WEBP", "RGBA", (160, 120))
    with pytest.raises(UpscaleError, match="PNG ou WebP"):
        logic.enlarge(source, tmp_path / "p.jpg", Options(4), models)
    assert not (tmp_path / "p.jpg").exists()


def test_notes_reach_the_result(here, tmp_path, models):
    source = tmp_path / "a.tif"
    Image.new("CMYK", (4, 4)).save(source)
    result = logic.enlarge(source, tmp_path / "p.jpg", Options(), models)
    assert result.notes == (images.NOTE_CMYK,)


# -- limites -----------------------------------------------------------------
def info(width, height):
    return logic.ImageInfo(width, height, "PNG", False, ())


def test_output_size():
    assert logic.output_size(info(1920, 1080), Options(4)) == (7680, 4320)
    assert logic.output_size(info(5000, 5000), Options(2)) == (10_000, 10_000)
    with pytest.raises(UpscaleError, match="Em 2x, esta imagem cabe"):
        logic.output_size(info(2501, 2500), Options(4))
    for factor in (2, 4):
        with pytest.raises(UpscaleError) as caught:
            logic.output_size(info(5001, 5000), Options(factor))
        assert "cabe" not in str(caught.value)


@pytest.mark.parametrize("options", [Options(3), Options(quality="outro")])
def test_invalid_options(options):
    with pytest.raises(UpscaleError):
        logic.output_size(info(5, 5), options)


def never(*_args, **_kwargs):
    pytest.fail("o processo não deveria começar")


def test_refusals_come_before_the_process(monkeypatch, tmp_path, models):
    monkeypatch.setattr(logic, "run_process", never)
    source, _ = picture(tmp_path)
    before = source.read_bytes()
    with pytest.raises(UpscaleError, match="substituir a original"):
        logic.enlarge(source, tmp_path / "." / "foto.png", Options(), models)
    assert source.read_bytes() == before

    big = tmp_path / "grande.png"
    Image.new("1", (2600, 2600)).save(big)
    with pytest.raises(UpscaleError, match="Em 2x"):
        logic.enlarge(big, tmp_path / "p.png", Options(4), models)
    with pytest.raises(UpscaleError, match="não foi baixado"):
        logic.enlarge(source, tmp_path / "p.png", Options(), tmp_path / "vazia")

    monkeypatch.setattr(logic, "available_memory", lambda: 1_840_000_000)
    with pytest.raises(UpscaleError, match="Há só 1,8 GB .* precisa de 2,5 GB"):
        logic.enlarge(source, tmp_path / "p.png", Options(), models)
    assert not (tmp_path / "p.png").exists()


def test_unknown_free_memory_does_not_refuse(here, tmp_path, models):
    here.setattr(logic, "available_memory", lambda: None)
    source, _ = picture(tmp_path)
    assert logic.enlarge(source, tmp_path / "p.png", Options(), models).width == 80


# -- erros -------------------------------------------------------------------
@pytest.mark.parametrize(
    "error, expected",
    [
        (MemoryError(), "2x"),
        (OSError(errno.ENOSPC, "Disco cheio", "C:/segredo"), "Disco cheio"),
        (RuntimeError("C:/segredo"), "RuntimeError"),
        (InferenceError("O modelo não serve."), "O modelo não serve."),
    ],
)
def test_failure_inside_the_process(here, tmp_path, models, error, expected):
    def failing(_destination, _color, _original):
        (tmp_path / "p.png").write_bytes(b"pela metade")
        raise error

    here.setattr(worker.images, "save", failing)
    source, _ = picture(tmp_path)
    with pytest.raises(UpscaleError, match=expected) as caught:
        logic.enlarge(source, tmp_path / "p.png", Options(), models)
    assert "segredo" not in str(caught.value)
    assert not (tmp_path / "p.png").exists()


def test_corrupted_image(here, tmp_path, models):
    source, _ = picture(tmp_path, 200, 200)
    source.write_bytes(source.read_bytes()[:5_000])
    with pytest.raises(UpscaleError, match="estar inteiro"):
        logic.enlarge(source, tmp_path / "p.png", Options(), models)


# -- processo separado -------------------------------------------------------
def test_limit_comes_before_numpy():
    """O numpy reserva memória ao ser importado: o teto e o OPENBLAS_NUM_THREADS vêm antes."""
    code = (
        "import os, sys\n"
        f"import {worker.__name__} as worker\n"
        "worker.limit_memory = lambda limit: print(\n"
        "    limit, {'numpy', 'PIL', 'onnxruntime'} & set(sys.modules),\n"
        "    os.environ['OPENBLAS_NUM_THREADS']\n"
        ")\n"
        "worker._prepare_process(worker.MEMORY_LIMIT)\n"
    )
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert done.stdout.split() == [str(4 * 1024**3), "set()", "1"], done.stderr


def test_changed_model_is_not_loaded(tmp_path, models):
    """Processo de verdade: o arquivo tem o tamanho certo, mas não o conteúdo."""
    source, _ = picture(tmp_path)
    with pytest.raises(UpscaleError, match="corrompido ou foi alterado"):
        logic.enlarge(source, tmp_path / "p.png", Options(), models)


def test_real_lack_of_memory_ends_only_the_process(tmp_path, models):
    source, _ = picture(tmp_path)
    with pytest.raises(UpscaleError, match="Faltou memória .* 2x"):
        logic.enlarge(source, tmp_path / "p.png", Options(4), models, target=starving_run)
    assert not (tmp_path / "p.png").exists()


def test_process_that_dies_without_an_answer(tmp_path, models):
    source, _ = picture(tmp_path)
    with pytest.raises(UpscaleError, match="encerrou sem resposta.*Feche outros programas"):
        logic.enlarge(source, tmp_path / "p.png", Options(), models, target=dying_run)
    assert not (tmp_path / "p.png").exists()


def test_cancel_ends_the_process_and_leaves_nothing(tmp_path, models):
    source, _ = picture(tmp_path, 900, 900)
    partial, cancel, status = tmp_path / "p.png", threading.Event(), Status()

    def watch():
        while not partial.exists():
            time.sleep(0.02)
        cancel.set()

    threading.Thread(target=watch, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(Cancelled, match="cancelada"):
        logic.enlarge(
            source, partial, Options(), models, status=status, cancel=cancel, target=slow_run
        )
    assert time.monotonic() - started < 30
    # No Windows, o arquivo que o outro processo mantém aberto só some se ele terminou.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["foto.png", "modelos"]


def test_cancelled_before_starting(tmp_path, models):
    source, _ = picture(tmp_path)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        logic.enlarge(source, tmp_path / "p.png", Options(), models, cancel=cancel)


# -- pasta dos modelos -------------------------------------------------------
def test_default_models_dir(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path)}
    app = tmp_path / "Featherbox" / "models" / "ampliar_imagem"
    own = tmp_path / "ampliar_imagem" / "modelos"
    assert logic.default_models_dir(env) == own
    assert not own.exists()

    def put(folder, quality):
        chosen = model.MODELS[quality]
        path = folder / chosen.folder / chosen.file.name
        path.parent.mkdir(parents=True)
        with path.open("wb") as stream:
            stream.truncate(chosen.file.size)

    app.mkdir(parents=True)
    assert logic.default_models_dir(env) == app
    put(own, "maximo")
    assert logic.default_models_dir(env) == own
    put(app, "rapido")
    assert logic.default_models_dir(env) == app
    assert logic.default_models_dir(env, "maximo") == own


# -- placa de vídeo ------------------------------------------------------------
def test_card_is_used_when_given(here, tmp_path, models):
    source, _ = picture(tmp_path)
    used = []
    network = repeat_network(None, None)
    here.setattr(worker, "_load", lambda _path, card: used.append(card) or network)
    card = tmp_path / "placa"
    result = logic.enlarge(source, tmp_path / "p.png", Options(4), models, gpu=card)
    assert result == logic.Result(160, 120, (), gpu=True) and used == [card]


def test_card_that_fails_is_redone_on_the_processor(here, tmp_path, models):
    source, pixels = picture(tmp_path)
    good = repeat_network(None, None)

    def load(_path, card):
        return (lambda piece: good(piece) * np.nan) if card else good  # lixo da placa

    here.setattr(worker, "_load", load)
    status = Status()
    partial = tmp_path / "p.png"
    result = logic.enlarge(
        source, partial, Options(4), models, status=status, gpu=tmp_path / "placa"
    )
    assert result == logic.Result(160, 120, (gpu.FELL_BACK,), gpu=False)
    with Image.open(partial) as image:
        np.testing.assert_array_equal(np.asarray(image), pixels.repeat(4, 0).repeat(4, 1))
    assert status == Status("Gravando…", 1.0, 0.0)


def test_card_that_ends_the_process_is_redone(tmp_path, models):
    source, _ = picture(tmp_path)
    result = logic.enlarge(
        source, tmp_path / "p.png", Options(), models, gpu=tmp_path, target=dies_on_the_card
    )
    assert result == logic.Result(1, 2, (gpu.FELL_BACK,)) and not (tmp_path / "p.png").exists()


def test_error_of_the_image_is_not_blamed_on_the_card(here, tmp_path, models):
    source, _ = picture(tmp_path)
    here.setattr(worker, "_load", lambda *_: pytest.fail("não chega aqui"))
    here.setattr(worker.images, "load", lambda _path: (_ for _ in ()).throw(UpscaleError("ruim")))
    with pytest.raises(UpscaleError, match="^ruim$"):
        logic.enlarge(source, tmp_path / "p.png", Options(), models, gpu=tmp_path)


@pytest.mark.skipif(
    not (os.environ.get("FEATHERBOX_TESTE_GPU") and os.environ.get("FEATHERBOX_TESTE_AMPLIAR")),
    reason="defina FEATHERBOX_TESTE_GPU e FEATHERBOX_TESTE_AMPLIAR (pasta com os modelos)",
)
@pytest.mark.parametrize("quality", ["rapido", "maximo"])
def test_real_card_gives_the_same_image(tmp_path, quality):
    """A diferença entre a placa e o processador não pode aparecer: até 1 nível em 255."""
    folder = Path(os.environ["FEATHERBOX_TESTE_AMPLIAR"])
    if model.locate(folder, quality) is None:
        pytest.skip("modelo ausente")
    y, x = np.mgrid[0:150, 0:200]
    pixels = np.stack([x, y, (x * y) % 256], -1).astype(np.uint8)
    source = tmp_path / "foto.png"
    Image.fromarray(pixels).save(source)
    found = []
    for name, card in (("cpu.png", None), ("gpu.png", Path(os.environ["FEATHERBOX_TESTE_GPU"]))):
        result = logic.enlarge(source, tmp_path / name, Options(4, quality), folder, gpu=card)
        assert result.gpu is (card is not None), result.notes
        with Image.open(tmp_path / name) as image:
            found.append(np.asarray(image).astype(int))
    assert np.abs(found[0] - found[1]).max() <= 1


# -- alvos dos processos separados -------------------------------------------
def starving_run(messages, task):
    worker.MEMORY_LIMIT = 500 * 1024**2
    worker.model.verify = lambda _path, _quality: None

    def hungry(_path, _gpu):
        return lambda piece: np.ones((1, 3, 20_000, 20_000), np.float32)

    worker._load = hungry
    worker.run(messages, task)


def dies_on_the_card(messages, task):
    if task["gpu"]:
        task["destination"].write_bytes(b"pela metade")
        os._exit(5)
    messages.put(("done", (1, 2, ())))


def dying_run(_messages, task):
    task["destination"].write_bytes(b"pela metade")
    os._exit(3)


def slow_run(_messages, task):
    with task["destination"].open("wb") as stream:
        stream.write(b"pela metade")
        stream.flush()
        time.sleep(60)
