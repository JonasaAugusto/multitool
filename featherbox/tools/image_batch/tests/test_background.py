import hashlib
import re
import threading

import pytest

from featherbox_kit.download import ModelError, ModelFile, Progress

from .. import background

CONTENT = b"modelo de mentira"
MODEL = background.Model(
    "rapido",
    "Rápido",
    ModelFile("falso.onnx", len(CONTENT), hashlib.sha256(CONTENT).hexdigest()),
    "https://exemplo.invalid/falso.onnx",
    "licença de teste",
)


@pytest.fixture
def models(tmp_path):
    folder = tmp_path / "modelos"
    (folder / MODEL.id).mkdir(parents=True)
    (folder / MODEL.id / MODEL.file.name).write_bytes(CONTENT)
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
