"""Download dos modelos contra um servidor local, sem internet."""

from __future__ import annotations

import dataclasses
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from featherbox_kit.download import ModelError, ModelFile, Progress

from .. import model

DATA = bytes(range(256)) * 400


@pytest.fixture
def server(monkeypatch):
    state = SimpleNamespace(data=DATA, requests=[])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = self.headers.get("Range")
            state.requests.append((self.path, wanted))
            start = int(wanted[6:-1]) if wanted else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(state.data) - start))
            self.end_headers()
            self.wfile.write(state.data[start:])

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setattr(model, "huggingface_url", lambda _r, _v, name: f"{address}/{name}")
    digest = hashlib.sha256(DATA).hexdigest()
    small = {
        quality: dataclasses.replace(chosen, file=ModelFile(f"{quality}.onnx", len(DATA), digest))
        for quality, chosen in model.MODELS.items()
    }
    monkeypatch.setattr(model, "MODELS", small)
    yield state
    httpd.shutdown()
    httpd.server_close()


def download(folder, quality="rapido"):
    return model.download(folder, quality, Progress(), threading.Event())


@pytest.mark.parametrize(
    "quality, size, url",
    [
        (
            "rapido",
            4_871_181,
            "https://huggingface.co/Heliosoph/realesrgan-onnx/resolve/"
            "488e5dda07333179f229a6205d92135eea4c25e9/realesr-general-x4v3.onnx",
        ),
        (
            "maximo",
            67_051_616,
            "https://huggingface.co/SceneWorks/real-esrgan-onnx/resolve/"
            "09f741bac80a246b407da3ee902bf5f3291b602f/real_esrgan_x4.onnx",
        ),
    ],
)
def test_official_files_are_pinned(quality, size, url):
    chosen = model.MODELS[quality]
    assert chosen.file.size == size
    assert len(chosen.file.sha256) == 64
    assert model.huggingface_url(chosen.repository, chosen.revision, chosen.file.name) == url
    assert "BSD-3-Clause" in chosen.license_note and chosen.repository in chosen.license_note


def test_download_only_when_asked(server, tmp_path):
    assert model.locate(tmp_path, "maximo") is None
    assert server.requests == []
    path = download(tmp_path, "maximo")
    assert path == tmp_path / "RealESRGAN_x4plus" / "maximo.onnx"
    assert path.read_bytes() == DATA
    assert model.locate(tmp_path, "maximo") == path
    assert model.locate(tmp_path, "rapido") is None
    model.verify(path, "maximo")
    download(tmp_path, "maximo")
    assert server.requests == [("/maximo.onnx", None)]


def test_download_resumes(server, tmp_path):
    part = tmp_path / "realesr-general-x4v3" / "rapido.onnx.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(DATA[:30_000])
    assert model.locate(tmp_path, "rapido") is None
    assert download(tmp_path).read_bytes() == DATA
    assert server.requests == [("/rapido.onnx", "bytes=30000-")]


def test_wrong_content_is_refused(server, tmp_path):
    server.data = DATA[:-1] + b"x"
    with pytest.raises(ModelError, match="SHA-256"):
        download(tmp_path)
    assert model.locate(tmp_path, "rapido") is None
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_file_changed_after_download(server, tmp_path):
    path = download(tmp_path)
    path.write_bytes(DATA[:-1] + b"x")  # mesmo tamanho: só o hash percebe
    assert model.locate(tmp_path, "rapido") == path
    with pytest.raises(ModelError, match="corrompido"):
        model.verify(path, "rapido")
    assert download(tmp_path).read_bytes() == DATA


def test_verify_without_file(tmp_path):
    with pytest.raises(ModelError, match="não foi encontrado"):
        model.verify(tmp_path / "nada.onnx", "rapido")


def test_remove_only_this_model(server, tmp_path):
    fast, slow = download(tmp_path, "rapido"), download(tmp_path, "maximo")
    model.remove(tmp_path, "rapido")
    assert not fast.parent.exists()
    assert slow.is_file()
    model.remove(tmp_path, "rapido")
