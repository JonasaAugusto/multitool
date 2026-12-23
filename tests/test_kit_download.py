"""Download de modelos do kit contra um servidor local e isolamento do pacote."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import download
from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    ModelFile,
    Progress,
    fetch,
    huggingface_url,
)

ROOT = Path(__file__).resolve().parent.parent
DATA = bytes(range(256)) * 4096  # 1 MB
REVISION = "a" * 40


def model_file(name="modelo.bin", data=DATA):
    return ModelFile(name, len(data), hashlib.sha256(data).hexdigest())


@pytest.fixture
def server():
    """Ajuste .data, .ranges (aceita Range?), .limit (bytes por resposta) e .slow no teste."""
    state = SimpleNamespace(data=DATA, ranges=True, limit=None, slow=False, requests=[])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = self.headers.get("Range")
            state.requests.append(wanted)
            start = int(wanted[6:-1]) if wanted and state.ranges else 0
            body = state.data[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            body = body[: state.limit]
            try:
                for i in range(0, len(body), 65536):
                    self.wfile.write(body[i : i + 65536])
                    if state.slow:
                        time.sleep(0.1)
            except OSError:
                pass  # o cliente cancelou
            self.close_connection = True

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_address[1]}/arquivo"
    yield state
    httpd.shutdown()
    httpd.server_close()


def run(server, folder, file=None, cancel=None, progress=None):
    file = file or model_file()
    return fetch(folder, [(server.url, file)], progress or Progress(), cancel or threading.Event())


def test_download_and_skip_when_complete(server, tmp_path):
    progress = Progress()
    file = model_file("onnx/modelo.bin")
    run(server, tmp_path, file, progress=progress)
    assert (tmp_path / "onnx" / "modelo.bin").read_bytes() == DATA
    assert progress.fraction == 1.0
    assert download.is_complete(tmp_path, (file,))
    run(server, tmp_path, file)
    assert server.requests == [None]


@pytest.mark.parametrize("ranges", [True, False])
def test_interrupted_download_resumes(server, tmp_path, ranges):
    server.limit = 300_000
    with pytest.raises(ModelError):
        run(server, tmp_path)
    part = tmp_path / "modelo.bin.part"
    saved = part.stat().st_size
    assert 0 < saved < len(DATA)
    assert not (tmp_path / "modelo.bin").exists()
    assert download.downloaded_bytes(tmp_path, (model_file(),)) == saved

    server.limit, server.ranges = None, ranges
    run(server, tmp_path)
    assert server.requests == [None, f"bytes={saved}-"]
    assert (tmp_path / "modelo.bin").read_bytes() == DATA
    assert not part.exists()


@pytest.mark.parametrize("data", [DATA[:-1] + b"x", DATA + b"sobra"])
def test_wrong_content_is_discarded(server, tmp_path, data):
    server.data = data
    with pytest.raises(ModelError, match="corrompido"):
        run(server, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_no_space_fails_before_any_request(server, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda folder: SimpleNamespace(free=1024))
    with pytest.raises(ModelError, match="Espaço insuficiente"):
        run(server, tmp_path)
    assert server.requests == []


def test_wrong_size_final_file_counts_as_missing(tmp_path):
    (tmp_path / "modelo.bin").write_bytes(b"velho")
    assert download.downloaded_bytes(tmp_path, (model_file(),)) == 0


def test_cancel_keeps_partial_file(server, tmp_path):
    server.slow = True
    cancel, progress = threading.Event(), Progress()
    moment = []

    def stop():
        while not progress.done:
            time.sleep(0.01)
        moment.append(time.monotonic())
        cancel.set()

    threading.Thread(target=stop, daemon=True).start()
    with pytest.raises(DownloadCancelled):
        run(server, tmp_path, cancel=cancel, progress=progress)
    assert time.monotonic() - moment[0] < 1
    assert 0 < (tmp_path / "modelo.bin.part").stat().st_size < len(DATA)
    assert not (tmp_path / "modelo.bin").exists()

    server.slow = False
    run(server, tmp_path)
    assert server.requests[-1].startswith("bytes=")
    assert (tmp_path / "modelo.bin").read_bytes() == DATA


def test_huggingface_url():
    assert huggingface_url("dono/modelo-v1.0", REVISION, "onnx/a b.onnx") == (
        f"https://huggingface.co/dono/modelo-v1.0/resolve/{REVISION}/onnx/a%20b.onnx"
    )
    for revision in ("main", "v1.0", "a" * 39, "g" * 40, "a" * 40 + "\n"):
        with pytest.raises(ModelError):
            huggingface_url("dono/modelo", revision, "a.bin")
    for repository in ("dono", "../x", "dono/modelo/extra", "dono/.."):
        with pytest.raises(ModelError):
            huggingface_url(repository, REVISION, "a.bin")


@pytest.mark.parametrize(
    "name",
    ["../fora", "a/../../fora", "/etc/x", "C:/x", "C:x", "..\\fora", "\\\\srv\\x", "", "a//b"],
)
def test_unsafe_names_are_refused(name):
    with pytest.raises(ModelError):
        ModelFile(name, 1, "0" * 64)
    with pytest.raises(ModelError):
        huggingface_url("dono/modelo", REVISION, name)


ISOLATED = """
import importlib, pkgutil, sys
sys.path.insert(0, sys.argv[1])

class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("featherbox", "PySide6"):
            raise ImportError(f"o kit não pode importar {name}")

sys.meta_path.insert(0, Block())
import featherbox_kit
for name in ("ai", "programs", "files", "download"):
    importlib.import_module(f"featherbox_kit.{name}")
assert "httpx" not in sys.modules, "httpx carregado cedo demais"
names = [m.name for m in pkgutil.iter_modules(featherbox_kit.__path__) if m.name != "qt"]
for name in names:
    importlib.import_module(f"featherbox_kit.{name}")
print(*sorted(names))
"""


def test_kit_works_without_app_and_qt(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", "-c", ISOLATED, str(ROOT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert {"ai", "deepseek", "download", "files", "programs"} <= set(result.stdout.split())
