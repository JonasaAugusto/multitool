"""Contrato do motor e catálogo, sem internet e sem modelo real."""

from __future__ import annotations

import hashlib
import os
import pickle
import subprocess
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from featherbox_kit.download import DownloadCancelled, ModelError, ModelFile, Progress

from .. import catalog
from ..engine import EngineError, Layout
from . import fake_engine

DATA = bytes(range(256)) * 400
NAME = "onnx/pequeno.onnx"
MODEL = catalog.Model(
    id="teste",
    title="Modelo de teste",
    folder="modelo_teste",
    repository="conta/teste",
    revision="0" * 40,
    file=ModelFile(NAME, len(DATA), hashlib.sha256(DATA).hexdigest()),
    license_note="Licença de teste.",
    data_note="Sem dados de treino.",
    quality_note="Só para testes.",
    memory_limit=1024**3,
    load=fake_engine.load_same,
)

BLOCK = np.linspace(-1, 1, 2 * fake_engine.LAYOUT.segment, dtype=np.float32).reshape(2, -1)


@pytest.mark.parametrize(
    ("segment", "step", "fade"),
    [(100, 0, 10), (100, -1, 10), (100, 101, 10), (100, 50, 51), (100, 50, -1), (0, 0, 0)],
)
def test_layout_refuses_impossible_values(segment, step, fade):
    with pytest.raises(ValueError):
        Layout(segment, step, fade)


def test_layout_accepts_the_limits():
    assert Layout(100, 100, 50).normalize is False
    assert Layout(100, 1, 0, normalize=True).normalize


@pytest.mark.parametrize(
    ("load", "gains"),
    [
        (fake_engine.load_same, [1.0] * 5),
        (fake_engine.load_half, [0.5] * 5),
        (fake_engine.load_varying, [1.0, 0.25, 0.75, 0.5, 1.0]),
    ],
)
def test_fake_engine_modes(load, gains):
    engine = load(Path("nada"))
    for gain in gains:
        output = engine.vocals(BLOCK)
        assert output.dtype == np.float32
        assert np.array_equal(output, BLOCK * np.float32(gain))


def test_fake_engine_fails():
    with pytest.raises(EngineError):
        fake_engine.load_failing(Path("nada")).vocals(BLOCK)


def test_fake_engine_refuses_block_out_of_contract():
    with pytest.raises(AssertionError):
        fake_engine.load_same(Path("nada")).vocals(BLOCK[:, :-1])


@pytest.mark.parametrize("mode", ["same", "half", "varying", "failing"])
def test_loaders_can_reach_another_process(mode):
    load = getattr(fake_engine, f"load_{mode}")
    assert pickle.loads(pickle.dumps(load)) is load


@pytest.fixture
def server(monkeypatch):
    state = SimpleNamespace(data=DATA, requests=[], addresses=[])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = self.headers.get("Range")
            state.requests.append(wanted)
            start = int(wanted[6:-1]) if wanted else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(state.data) - start))
            self.end_headers()
            self.wfile.write(state.data[start:])

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    official = catalog.huggingface_url

    def local(repository, revision, name):
        state.addresses.append(official(repository, revision, name))
        return f"http://127.0.0.1:{httpd.server_address[1]}/{name}"

    monkeypatch.setattr(catalog, "huggingface_url", local)
    yield state
    httpd.shutdown()
    httpd.server_close()


def download(folder, cancel=None):
    return catalog.download(MODEL, folder, Progress(), cancel or threading.Event())


def test_no_model_is_chosen_and_import_is_light():
    assert catalog.CHOSEN is None
    code = (
        f"import sys, {catalog.__name__}\n"
        "heavy = {'numpy', 'onnxruntime', 'httpx'} & set(sys.modules)\n"
        "sys.exit(', '.join(sorted(heavy)) or 0)"
    )
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, [os.getcwd(), *sys.path]))}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("folder", ["", ".", "..", "a/b", "a\\b", "C:"])
def test_folder_must_be_a_simple_name(folder):
    with pytest.raises(ValueError, match="pasta"):
        replace(MODEL, folder=folder)


@pytest.mark.parametrize("change", [{"size": 0}, {"sha256": ""}, {"sha256": "A" * 64}])
def test_size_and_hash_are_mandatory(change):
    with pytest.raises(ValueError, match="SHA-256"):
        replace(MODEL, file=replace(MODEL.file, **change))


def test_license_is_mandatory():
    with pytest.raises(ValueError, match="licença"):
        replace(MODEL, license_note=" ")


def test_download_only_when_asked(server, tmp_path):
    assert catalog.locate(MODEL, tmp_path) is None
    assert server.requests == []
    path = download(tmp_path)
    assert path == tmp_path / "modelo_teste" / "onnx" / "pequeno.onnx"
    assert path.read_bytes() == DATA
    assert catalog.locate(MODEL, tmp_path) == path
    catalog.verify(MODEL, path)
    download(tmp_path)
    assert server.requests == [None]
    assert set(server.addresses) == {
        f"https://huggingface.co/conta/teste/resolve/{'0' * 40}/onnx/pequeno.onnx"
    }


def test_download_resumes(server, tmp_path):
    part = tmp_path / MODEL.folder / f"{NAME}.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(DATA[:30_000])
    assert catalog.locate(MODEL, tmp_path) is None
    assert download(tmp_path).read_bytes() == DATA
    assert server.requests == ["bytes=30000-"]


def test_cancelled_download_leaves_no_model(server, tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        download(tmp_path, cancel)
    assert catalog.locate(MODEL, tmp_path) is None


def test_wrong_content_is_refused(server, tmp_path):
    server.data = DATA[:-1] + b"x"
    with pytest.raises(ModelError, match="SHA-256"):
        download(tmp_path)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_file_changed_after_download(server, tmp_path):
    path = download(tmp_path)
    path.write_bytes(DATA[:-1] + b"x")  # mesmo tamanho: só o hash percebe
    assert catalog.locate(MODEL, tmp_path) == path
    with pytest.raises(ModelError, match="corrompido"):
        catalog.verify(MODEL, path)
    assert download(tmp_path).read_bytes() == DATA


def test_verify_without_file(tmp_path):
    with pytest.raises(ModelError, match="não foi encontrado"):
        catalog.verify(MODEL, tmp_path / "nada.onnx")


def test_remove_only_this_model(server, tmp_path):
    download(tmp_path)
    other = tmp_path / "outro.bin"
    other.write_bytes(b"1")
    catalog.remove(MODEL, tmp_path)
    assert list(tmp_path.iterdir()) == [other]
    catalog.remove(MODEL, tmp_path)
