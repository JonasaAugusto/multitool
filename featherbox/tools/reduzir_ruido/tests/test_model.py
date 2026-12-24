"""Download do modelo contra um servidor local, sem internet."""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from featherbox_kit.download import ModelError, ModelFile, Progress

from .. import model

DATA = bytes(range(256)) * 400
NAME = "onnx/pequeno.onnx"


@pytest.fixture
def server(monkeypatch):
    state = SimpleNamespace(data=DATA, requests=[])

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
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setattr(model, "huggingface_url", lambda _r, _v, name: f"{address}/{name}")
    file = ModelFile(NAME, len(DATA), hashlib.sha256(DATA).hexdigest())
    monkeypatch.setattr(model, "FILE", file)
    yield state
    httpd.shutdown()
    httpd.server_close()


def download(folder):
    return model.download(folder, Progress(), threading.Event())


def test_official_file_is_pinned():
    assert model.FILE.size == 10_493_337
    assert len(model.FILE.sha256) == 64
    url = model.huggingface_url(model.REPOSITORY, model.REVISION, model.FILE.name)
    assert url == (
        "https://huggingface.co/Ceva-IP/DPDFNet/resolve/"
        "dd6818d00f50c836fed43a6243ebe49116de5964/onnx/dpdfnet2_48khz_hr.onnx"
    )


def test_download_only_when_asked(server, tmp_path):
    assert model.locate(tmp_path) is None
    assert server.requests == []
    path = download(tmp_path)
    assert path == tmp_path / model.FOLDER / "onnx" / "pequeno.onnx"
    assert path.read_bytes() == DATA
    assert model.locate(tmp_path) == path
    model.verify(path)
    download(tmp_path)
    assert server.requests == [None]


def test_download_resumes(server, tmp_path):
    part = tmp_path / model.FOLDER / f"{NAME}.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(DATA[:30_000])
    assert model.locate(tmp_path) is None
    assert download(tmp_path).read_bytes() == DATA
    assert server.requests == ["bytes=30000-"]


def test_wrong_content_is_refused(server, tmp_path):
    server.data = DATA[:-1] + b"x"
    with pytest.raises(ModelError, match="SHA-256"):
        download(tmp_path)
    assert model.locate(tmp_path) is None
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_file_changed_after_download(server, tmp_path):
    path = download(tmp_path)
    path.write_bytes(DATA[:-1] + b"x")  # mesmo tamanho: só o hash percebe
    assert model.locate(tmp_path) == path
    with pytest.raises(ModelError, match="corrompido"):
        model.verify(path)
    assert download(tmp_path).read_bytes() == DATA


def test_verify_without_file(tmp_path):
    with pytest.raises(ModelError, match="não foi encontrado"):
        model.verify(tmp_path / "nada.onnx")


def test_remove_only_this_model(server, tmp_path):
    download(tmp_path)
    other = tmp_path / "outro.bin"
    other.write_bytes(b"1")
    model.remove(tmp_path)
    assert list(tmp_path.iterdir()) == [other]
    model.remove(tmp_path)
