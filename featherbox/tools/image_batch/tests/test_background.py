import dataclasses
import hashlib
import os
import queue
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from featherbox_kit import gpu
from featherbox_kit.download import ModelError, ModelFile, Progress
from featherbox_kit.processes import ProcessCancelled

from .. import background, logic

CONTENT = b"modelo de mentira"
MODEL = background.Model(
    "rapido",
    "Rápido",
    ModelFile("falso.onnx", len(CONTENT), hashlib.sha256(CONTENT).hexdigest()),
    "https://exemplo.invalid/falso.onnx",
    "licença de teste",
)
BEST = dataclasses.replace(MODEL, id="melhor")


@pytest.fixture
def models(tmp_path):
    folder = tmp_path / "modelos"
    for model in (MODEL, BEST):
        (folder / model.id).mkdir(parents=True)
        (folder / model.id / model.file.name).write_bytes(CONTENT)
    return folder


# -- modelos -----------------------------------------------------------------
def test_models_are_pinned_and_say_the_license():
    for key, model in background.MODELS.items():
        assert model.id == key and model.url.startswith("https://github.com/danielgatis/rembg/")
        assert model.url.endswith("/v0.0.0/" + model.file.name)
        assert re.fullmatch(r"[0-9a-f]{64}", model.file.sha256) and "Apache-2.0" in model.license
    assert background.MODELS["rapido"].file.size < background.MODELS["melhor"].file.size


def test_locate_verify_and_remove(models):
    path = background.locate(models, MODEL)
    assert path is not None
    background.verify(path, MODEL)
    path.write_bytes(CONTENT[::-1])  # mesmo tamanho, outro conteúdo
    with pytest.raises(ModelError, match="corrompido"):
        background.verify(path, MODEL)
    path.write_bytes(CONTENT[:-1])
    assert background.locate(models, MODEL) is None
    background.remove(models, MODEL)
    assert models.is_dir() and not path.parent.exists()
    with pytest.raises(ModelError, match="não foi encontrado"):
        background.verify(path, MODEL)


def test_download_replaces_a_corrupted_model(models, monkeypatch):
    calls = []

    def fake_fetch(folder, sources, progress, cancel):
        calls.append((folder, sources, (folder / MODEL.file.name).exists()))
        return folder

    monkeypatch.setattr(background, "fetch", fake_fetch)
    path = background.download(models, MODEL, Progress(), threading.Event())
    assert path == models / "rapido" / "falso.onnx"
    path.write_bytes(CONTENT[::-1])
    background.download(models, MODEL, Progress(), threading.Event())
    source = (models / "rapido", [(MODEL.url, MODEL.file)])
    assert calls == [(*source, True), (*source, False)]


def test_app_folder_is_used_only_when_it_has_a_model(tmp_path, monkeypatch):
    monkeypatch.setattr(background, "MODELS", {MODEL.id: MODEL})
    env = {"LOCALAPPDATA": str(tmp_path)}
    assert background.default_models_dir(env) == tmp_path / "image_batch" / "modelos"
    assert not any(tmp_path.iterdir())
    app = tmp_path / "Featherbox" / "models" / "image_batch"
    (app / MODEL.id).mkdir(parents=True)
    (app / MODEL.id / MODEL.file.name).write_bytes(CONTENT)
    assert background.default_models_dir(env) == app


# -- processo ----------------------------------------------------------------
def _half(width=4, height=4):
    """Máscara com o assunto na metade de cima."""
    top = height // 2
    return background.Mask(width, height, b"\xff" * width * top + b"\0" * width * (height - top))


def without_subject(messages, task):
    empty, full = background.Mask(4, 4, bytes(16)), background.Mask(4, 4, b"\xff" * 16)
    for path, mask in zip(task["paths"], (empty, full, _half()), strict=True):
        messages.put(("start", path))
        messages.put(("result", mask))
    messages.put(("done", None))


def reads_all(messages, task):
    with task["paths"][0].with_name("processos.txt").open("a") as log:
        log.write(f"{os.getpid()}\n")
    for path in task["paths"]:
        messages.put(("start", path))
        broken = "ruim" in path.name
        messages.put(("result", f"{path.name}: ilegível" if broken else _half()))
    messages.put(("done", None))


def dies_on_bad(messages, task):
    for path in task["paths"]:
        if "mudo" not in path.name:
            messages.put(("start", path))
        if "ruim" in path.name:
            messages.close()
            messages.join_thread()
            os._exit(3)
        messages.put(("result", _half()))
    messages.put(("done", None))


def dies_at_once(messages, task):
    os._exit(3)


def refuses(messages, task):
    messages.put(("error", "Modelo recusado."))


def hangs(messages, task):
    messages.put(("start", task["paths"][0]))
    messages.put(("result", _half()))
    messages.put(("start", task["paths"][1]))
    time.sleep(120)


def test_one_process_for_the_batch_and_a_bad_image_is_told(models, tmp_path):
    paths = [tmp_path / name for name in ("a.png", "b.png", "ruim.png", "c.png", "d.png")]
    seen = []
    found = background.masks(
        [*paths, paths[0]],
        MODEL,
        models,
        on_progress=lambda *values: seen.append(values),
        target=reads_all,
    )
    assert list(found) == paths and found[paths[2]] == "ruim.png: ilegível"
    assert [found[path] for path in paths if path != paths[2]] == [_half()] * 4
    assert seen == [(number, 5) for number in range(1, 6)]
    assert len((tmp_path / "processos.txt").read_text().split()) == 1


@pytest.mark.parametrize("bad", ["ruim.png", "ruim mudo.png"])
def test_image_that_kills_the_process_does_not_stop_the_others(models, tmp_path, bad):
    paths = [tmp_path / name for name in ("a.png", bad, "b.png")]
    found = background.masks(paths, BEST, models, target=dies_on_bad)
    assert found[paths[0]] == found[paths[2]] == _half()
    assert found[paths[1]].startswith(f"{bad}: ") and "modelo rápido" in found[paths[1]]


def test_gives_up_after_some_crashes(models, tmp_path):
    paths = [tmp_path / f"ruim{number}.png" for number in range(4)] + [tmp_path / "a.png"]
    found = background.masks(paths, MODEL, models, target=dies_on_bad)
    assert list(found) == paths and all("memória" in text for text in found.values())
    assert "modelo rápido" not in found[paths[0]]  # já é o que está em uso


def test_model_that_cannot_be_used_stops_everything(models, tmp_path):
    path = tmp_path / "a.png"
    with pytest.raises(logic.ImageError, match="^Modelo recusado.$"):
        background.masks([path], BEST, models, target=refuses)
    with pytest.raises(logic.ImageError, match="memória.*modelo rápido"):
        background.masks([path], BEST, models, target=dies_at_once)
    with pytest.raises(logic.ImageError, match="não foi baixado"):
        background.masks([path], MODEL, tmp_path / "vazia", target=refuses)
    with pytest.raises(logic.ImageError, match="Limite"):
        background.masks([Path(str(n)) for n in range(501)], MODEL, models, target=refuses)


def test_cancel_ends_the_process(models, tmp_path):
    cancel = threading.Event()
    started = time.monotonic()
    with pytest.raises(ProcessCancelled):
        background.masks(
            [tmp_path / "a.png", tmp_path / "b.png"],
            MODEL,
            models,
            cancel=cancel,
            on_progress=lambda *_: cancel.set(),
            target=hangs,
        )
    assert time.monotonic() - started < 60


# -- dentro do processo ------------------------------------------------------
def _bright(data):
    """Rede falsa: é assunto o que for claro."""
    assert data.shape == (1, 3, 320, 320) and data.dtype == np.float32
    return (data.mean(axis=1, keepdims=True) > 1).astype(np.float32)


def _scene(path, size, box, **save):
    image = Image.new("RGB", size, (20, 20, 20))
    image.paste((250, 250, 250), box)
    image.save(path, **save)
    return path


def _run_worker(monkeypatch, models, paths, network, model=MODEL, **more):
    monkeypatch.setattr(background, "limit_memory", lambda limit: True)
    monkeypatch.setattr(background.signal, "signal", lambda *_: None)
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")
    monkeypatch.setattr(background, "_load", lambda path: network)
    messages = queue.Queue()
    file = models / model.id / "falso.onnx"
    background.worker(messages, {"paths": paths, "model": model, "file": file, **more})
    return [messages.get() for _ in range(messages.qsize())]


def test_worker_answers_for_each_image(monkeypatch, models, tmp_path):
    good = _scene(tmp_path / "a.png", (90, 30), (0, 0, 30, 30))
    bad = tmp_path / "ruim.png"
    bad.write_bytes(b"nada")
    messages = _run_worker(monkeypatch, models, [bad, good], _bright)
    assert [kind for kind, _ in messages] == ["start", "result", "start", "result", "done"]
    assert messages[1][1].startswith("ruim.png: não foi possível abrir")
    left, _, right, _ = messages[3][1].image((90, 30)).point(lambda v: 255 * (v > 127)).getbbox()
    assert left == 0 and right == pytest.approx(30, abs=1)


def test_worker_explains_lack_of_memory(monkeypatch, models, tmp_path):
    def full(data):
        raise MemoryError

    path = _scene(tmp_path / "a.png", (90, 30), (0, 0, 30, 30))
    text = _run_worker(monkeypatch, models, [path], full, BEST)[1][1]
    assert text.startswith("a.png: Faltou memória") and "modelo rápido" in text


def test_worker_refuses_a_changed_model(monkeypatch, models, tmp_path):
    (models / MODEL.id / "falso.onnx").write_bytes(CONTENT[::-1])
    [(kind, text)] = _run_worker(monkeypatch, models, [tmp_path / "a.png"], _bright)
    assert kind == "error" and "corrompido" in text


def test_exif_orientation_comes_first(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # deitada: o lado esquerdo do arquivo é o topo da foto
    path = _scene(tmp_path / "a.jpg", (900, 300), (0, 0, 300, 300), exif=exif)
    shown = background._mask(path, _bright).image((300, 900)).point(lambda v: 255 * (v > 127))
    left, top, right, bottom = shown.getbbox()
    assert (left, top, right) == (0, 0, 300) and bottom == pytest.approx(300, abs=4)


@pytest.mark.filterwarnings("ignore:Image size")
def test_hundred_megapixels_become_a_small_mask(tmp_path):
    path = _scene(tmp_path / "a.jpg", (10_000, 10_000), (0, 0, 5_000, 10_000))
    mask = background._mask(path, _bright)
    assert (mask.width, mask.height, len(mask.data)) == (320, 320, 320 * 320)
    assert mask.image((10_000, 10_000)).size == (10_000, 10_000)


def test_what_is_already_transparent_is_not_a_subject(tmp_path):
    image = Image.new("RGBA", (100, 100), (255, 255, 255, 0))
    image.paste((255, 255, 255, 255), (0, 0, 50, 100))
    image.save(tmp_path / "a.png")
    box = background._mask(tmp_path / "a.png", _bright).image((100, 100)).getbbox()
    assert box[2] <= 52


def test_weak_answer_is_not_stretched(tmp_path):
    path = _scene(tmp_path / "a.png", (90, 30), (0, 0, 30, 30))
    assert max(background._mask(path, lambda data: _bright(data) * 0.09).data) < 25
    assert max(background._mask(path, lambda data: _bright(data) * 0.5).data) == 255


# -- sem assunto claro -------------------------------------------------------
def test_empty_or_full_mask_is_told(models, tmp_path):
    paths = [tmp_path / name for name in ("vazia.png", "cheia.png", "a.png")]
    found = background.masks(paths, MODEL, models, target=without_subject)
    assert found[paths[0]].startswith("vazia.png: assunto não identificado")
    assert found[paths[1]].startswith("cheia.png: assunto não identificado")
    assert found[paths[2]] == _half()


@pytest.mark.parametrize("rows,found", [(0, False), (1, True), (98, True), (99, False)])
def test_share_of_the_image(rows, found):
    mask = background.Mask(100, 100, b"\xff" * 100 * rows + bytes(100 * (100 - rows)))
    box = background.subject_box(mask, (1000, 500))
    assert box == ((0, 0, 1000, 5 * rows) if found else None)


def test_box_rounds_outwards():
    mask = background.Mask(4, 4, bytes(5) + b"\xff" + bytes(10))
    assert background.subject_box(mask, (10, 6)) == (2, 1, 5, 3)
    soft = background.Mask(4, 4, bytes(5) + b"\xff\x50\x20" + bytes(8))
    assert background.subject_box(soft, (40, 40)) == (10, 10, 30, 20)


# -- placa de vídeo ------------------------------------------------------------
def card_fails_midway(messages, task):
    """Na placa, responde a primeira imagem e para; no processador, responde todas."""
    for number, path in enumerate(task["paths"]):
        messages.put(("start", path))
        if task["gpu"] and number == 1:
            if "cai" in path.name:
                messages.close()
                messages.join_thread()  # a primeira resposta precisa chegar
                os._exit(5)
            messages.put(("error", "placa"))
            return
        messages.put(("result", _half(4, 4) if task["gpu"] else _half(8, 8)))
    messages.put(("done", None))


@pytest.mark.parametrize("name", ["cai", "erro"])
def test_what_the_card_did_not_finish_goes_to_the_processor(models, tmp_path, name):
    paths = [tmp_path / f"{name}{number}.png" for number in range(8)]
    warnings, steps = [], []
    found = background.masks(
        paths,
        MODEL,
        models,
        gpu=tmp_path,
        warn=warnings.append,
        on_progress=lambda done, total: steps.append((done, total)),
        target=card_fails_midway,
    )
    assert [found[path].width for path in paths] == [4] + [8] * 7
    assert warnings == [gpu.FELL_BACK] and steps == [(n, 8) for n in range(1, 9)]


@pytest.mark.parametrize(("model", "count", "used"), [(MODEL, 7, 0), (MODEL, 8, 1), (BEST, 4, 1)])
def test_few_images_stay_on_the_processor(models, tmp_path, monkeypatch, model, count, used):
    tasks = []

    def run(_target, task, *, on_message, **_options):
        tasks.append(task)
        for path in task["paths"]:
            on_message("start", path)
            on_message("result", _half())

    monkeypatch.setattr(background, "run_process", run)
    paths = [tmp_path / f"{number}.png" for number in range(count)]
    background.masks(paths, model, models, gpu=tmp_path)
    assert [task["gpu"] for task in tasks] == [tmp_path if used else None]


def test_worker_stops_when_the_card_fails(monkeypatch, models, tmp_path):
    def broken(_data):
        raise gpu.GpuError("A placa falhou.")

    monkeypatch.setattr(background, "_load_gpu", lambda _card, _path: broken)
    good = _scene(tmp_path / "a.png", (90, 30), (0, 0, 30, 30))
    bad = tmp_path / "ruim.png"
    bad.write_bytes(b"nada")
    found = _run_worker(monkeypatch, models, [bad, good, good], None, gpu=tmp_path)
    assert [kind for kind, _ in found] == ["start", "result", "start", "error"]


def test_invalid_values_of_the_card_are_an_error(monkeypatch):
    port = SimpleNamespace(name="x")
    session = SimpleNamespace(
        get_inputs=lambda: [port],
        get_outputs=lambda: [port],
        run=lambda _names, feed: [feed["x"] * np.nan],
    )
    monkeypatch.setattr(gpu, "open_session", lambda _card, _path: session)
    with pytest.raises(gpu.GpuError, match="inválidos"):
        background._load_gpu(Path("c"), Path("m"))(np.ones(3))


# -- modelo de verdade, só a pedido ------------------------------------------
@pytest.mark.skipif(
    not os.environ.get("FEATHERBOX_TESTE_FUNDO"),
    reason="aponte FEATHERBOX_TESTE_FUNDO para u2netp.onnx ou u2net.onnx",
)
def test_real_model(tmp_path, monkeypatch):
    source = Path(os.environ["FEATHERBOX_TESTE_FUNDO"])
    model = next(m for m in background.MODELS.values() if m.file.name == source.name)
    folder = tmp_path / "modelos" / model.id
    folder.mkdir(parents=True)
    (folder / source.name).write_bytes(source.read_bytes())
    scene = tmp_path / "cena.png"
    image = Image.new("RGB", (900, 300), (90, 140, 190))
    ImageDraw.Draw(image).ellipse((40, 60, 220, 240), fill=(210, 60, 40))
    image.save(scene)
    plain = tmp_path / "lisa.png"
    Image.new("RGB", (900, 300), (90, 140, 190)).save(plain)
    card = os.environ.get("FEATHERBOX_TESTE_GPU")
    if card:
        monkeypatch.setattr(background, "GPU_FROM", {})
        warnings = []
        fast = background.masks(
            [scene], model, tmp_path / "modelos", gpu=Path(card), warn=warnings.append
        )
    found = background.masks([scene, plain], model, tmp_path / "modelos")
    if card:
        pairs = zip(fast[scene].data, found[scene].data, strict=True)
        assert not warnings and max(abs(a - b) for a, b in pairs) <= 1
    box = background.subject_box(found[scene], (900, 300))
    assert box == pytest.approx((40, 60, 220, 240), abs=12)
    assert "não identificado" in found[plain]
