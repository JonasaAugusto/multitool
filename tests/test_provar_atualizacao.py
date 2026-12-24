"""O roteiro da prova só muda clones dela, e o servidor falha do jeito pedido."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from featherbox.core import update_manifest, update_source  # noqa: E402
from scripts import provar_atualizacao as prova  # noqa: E402

FILES = (
    "featherbox/__init__.py",
    "pyproject.toml",
    "featherbox/core/update_source.py",
    "packaging/launcher.py",
)


@pytest.fixture
def base(tmp_path):
    folder = tmp_path / "featherbox-fase12"
    folder.mkdir()
    return folder


@pytest.fixture
def clone(base):
    clone = base / "a"
    for name in FILES:
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, clone / name)
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    prova.git(clone, "add", ".")
    prova.git(clone, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "x")
    return clone


def test_only_a_proof_folder_is_accepted(tmp_path, base):
    assert prova.check_base(base) == base.resolve()
    for wrong in (tmp_path / "outra", ROOT, ROOT.parent):
        with pytest.raises(prova.ProofError):
            prova.check_base(wrong)


def test_clone_with_remote_or_outside_is_never_changed(base, clone, tmp_path):
    before = [(clone / name).read_bytes() for name in FILES]
    with pytest.raises(prova.ProofError):
        prova.patch_clone(clone, tmp_path / "featherbox-fase12-b", "9.0.0")
    prova.git(clone, "remote", "add", "origin", "https://github.com/JonasaAugusto/multitool")
    with pytest.raises(prova.ProofError, match="remoto"):
        prova.patch_clone(clone, base, "9.0.0")
    assert [(clone / name).read_bytes() for name in FILES] == before


def test_clone_gets_the_test_values(base, clone):
    prova.patch_clone(clone, base, "9.0.1")
    script = (
        "import sys,json;sys.path.insert(0,sys.argv[1]);"
        "import featherbox;from featherbox.core import update_source as u;"
        "print(json.dumps([featherbox.__version__,u.LATEST_URL,u.PUBLIC_KEYS,u.HOSTS]))"
    )
    env = {"PROVA_URL": "http://127.0.0.1:5", "PROVA_PUBLICA": "k1,k2", "SYSTEMROOT": "C:\\Windows"}
    output = subprocess.run(
        [sys.executable, "-c", script, str(clone)], env=env, capture_output=True, check=True
    ).stdout
    expected = ["9.0.1", "http://127.0.0.1:5/latest.json", ["k1", "k2"], ["127.0.0.1"]]
    assert json.loads(output) == expected
    compile((clone / "packaging" / "launcher.py").read_text("utf-8"), "launcher.py", "exec")


@pytest.fixture
def server(tmp_path, monkeypatch):
    installer = tmp_path / "x.exe"
    installer.write_bytes(bytes(range(256)) * 20_000)
    server = prova.Server()
    monkeypatch.setattr(update_source, "DOWNLOAD_PREFIX", f"{server.url}/download/")
    server.offer("9.0.1", installer, 500)
    yield server
    server.close()


def read(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as answer:
        return answer.read()


def test_server_signs_with_a_key_the_app_accepts(server):
    keys = server.public.split(",")
    release = update_manifest.verify(read(f"{server.url}/latest.json"), keys)
    assert release.version == "9.0.1" and read(release.url) == server.installer.read_bytes()
    assert server.downloads() == 1
    server.mode = "assinatura"
    with pytest.raises(update_manifest.UpdateError, match="assinatura"):
        update_manifest.verify(read(f"{server.url}/latest.json"), keys)


def test_server_fails_as_asked(server):
    url = f"{server.url}/download/v9.0.1/{prova.INSTALLER}"
    content = server.installer.read_bytes()
    server.mode = "trocado"
    changed = read(url)
    assert len(changed) == len(content) and changed != content
    server.mode = "cortado"
    with pytest.raises(Exception, match="IncompleteRead"):
        read(url)
    server.mode = "404"
    with pytest.raises(urllib.error.HTTPError):
        read(url)


def test_secrets_in_the_clear_are_found(tmp_path):
    secret = prova.SECRETS["deepseek_api_key"]
    (tmp_path / "limpo.txt").write_text("nada", "utf-8")
    (tmp_path / ".env").write_text(prova.ENV_SECRET, "utf-8")
    assert prova.leaks(tmp_path) == []
    (tmp_path / "a.log").write_text(f"x {secret}", "utf-8")
    (tmp_path / "b.bin").write_bytes(prova.ENV_SECRET.encode("utf-16-le"))
    assert sorted(prova.leaks(tmp_path)) == ["a.log", "b.bin"]
