"""Publicação: regras de segurança do workflow e os scripts, contra um GitHub de mentira."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from featherbox.core import update_source

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import assinar, fontes, publicar  # noqa: E402

TEXT = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
WORKFLOW = yaml.safe_load(TEXT)
BUILD, PUBLISH = WORKFLOW["jobs"]["montar"], WORKFLOW["jobs"]["publicar"]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
COMMIT = "a" * 40


def steps(*jobs) -> list[dict]:
    return [step for job in jobs for step in job["steps"]]


# -- workflow -----------------------------------------------------------------------
def test_only_a_manual_run_on_main_can_publish():
    assert list(WORKFLOW[True]) == ["workflow_dispatch"]  # "on" vira True no YAML
    assert list(WORKFLOW[True]["workflow_dispatch"]["inputs"]) == ["tag"]
    for job in (BUILD, PUBLISH):
        assert job["if"] == "github.ref == 'refs/heads/main'"
    assert WORKFLOW["concurrency"] == {"group": "publicar", "cancel-in-progress": False}


def test_each_job_has_only_the_permissions_it_needs():
    assert WORKFLOW["permissions"] == {}
    assert BUILD["permissions"] == {"contents": "read", "actions": "read"}
    assert PUBLISH["permissions"] == {"contents": "write"}
    assert "environment" not in BUILD and PUBLISH["environment"] == "release"
    assert PUBLISH["needs"] == "montar"


def test_the_key_exists_in_a_single_step_without_the_github_token():
    assert TEXT.count("secrets.") == 1
    [signing] = [s for s in steps(BUILD, PUBLISH) if "secrets." in json.dumps(s)]
    assert signing in PUBLISH["steps"]
    assert set(signing["env"]) == {"FEATHERBOX_SIGNING_KEY", "INSTALLED_SIZE"}
    assert signing["run"].startswith("python scripts/assinar.py latest ")
    assert "SIGNING_KEY" not in signing["run"]
    for job in (WORKFLOW, BUILD, PUBLISH):
        assert "SIGNING_KEY" not in json.dumps(job.get("env", {}))


def test_the_token_reaches_only_the_steps_that_use_it():
    with_token = [
        s["run"].split()[2] for s in steps(BUILD, PUBLISH) if "GH_TOKEN" in s.get("env", {})
    ]
    assert with_token == ["antes", "publicar"]
    assert all(
        "GH_TOKEN" not in json.dumps(job.get("env", {})) for job in (WORKFLOW, BUILD, PUBLISH)
    )


def test_values_never_enter_the_text_of_a_command():
    assert not [s["run"] for s in steps(BUILD, PUBLISH) if "${{" in s.get("run", "")]


@pytest.mark.parametrize("workflow", [WORKFLOW, CI], ids=["publicação", "CI"])
def test_actions_are_pinned_by_commit_and_do_not_keep_the_token(workflow):
    used = [s for s in steps(*workflow["jobs"].values()) if "uses" in s]
    assert used and all(re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", s["uses"]) for s in used)
    for step in used:
        if step["uses"].startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


def test_the_signing_job_installs_only_three_packages_with_hashes(tmp_path):
    installs = [s["run"] for s in PUBLISH["steps"] if "pip install" in s.get("run", "")]
    assert len(installs) == 1
    for option in ("--require-hashes", "--no-deps", "--only-binary :all:"):
        assert option in installs[0]
    assert publicar.main(["requisitos", "--saida", str(tmp_path / "r.txt")]) == 0
    lines = (tmp_path / "r.txt").read_text("utf-8").splitlines()
    names = [line.split("==")[0] for line in lines if line and not line.startswith(" ")]
    assert names == ["cffi", "cryptography", "pycparser"]
    assert sum("--hash=sha256:" in line for line in lines) > 20


def test_the_order_is_check_sign_check_publish():
    commands = [s.get("run", "") for s in PUBLISH["steps"]]

    def position(text: str) -> int:
        [index] = [i for i, command in enumerate(commands) if text in command]
        return index

    order = ["sha256sum --check", "pip install", "assinar.py latest", "assinar.py conferir"]
    places = [position(text) for text in [*order, "publicar.py publicar"]]
    assert places == sorted(places) and places[-1] == len(commands) - 1
    first = next(s["run"] for s in BUILD["steps"] if "run" in s)
    assert first == "python scripts/publicar.py antes"


def test_the_guide_matches_the_workflow():
    guide = (ROOT / "docs" / "PUBLICAR.md").read_text("utf-8")
    assert f"**Actions > {WORKFLOW['name']}" in guide and "FEATHERBOX_SIGNING_KEY" in guide
    assert "sete arquivos de código-fonte" in guide and len(fontes.SOURCES) == 7
    assert not re.search(r"(?i)users.jonas|\.planning", guide)


def test_ci_prepares_nsis_before_the_tests():
    names = [step.get("name") for step in CI["jobs"]["qualidade"]["steps"]]
    assert names.index("Preparar o NSIS") < names.index("Testes")


def test_powershell_steps_have_valid_syntax():
    blocks = [s["run"] for s in steps(BUILD, *CI["jobs"].values()) if "run" in s]
    script = (
        "$e=$null; $t=$null; $text=[Console]::In.ReadToEnd();"
        "[void][Management.Automation.Language.Parser]::ParseInput($text,[ref]$t,[ref]$e);"
        "$e | ForEach-Object { $_.Message }; exit $e.Count"
    )
    for block in blocks:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            input=block,
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert done.returncode == 0, block + done.stdout


# -- troca de chaves descrita em docs/PUBLICAR.md ------------------------------------------
def test_the_reserve_can_take_the_place_of_the_lost_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(assinar, "_refuse_onedrive", lambda _folder: None)
    sent = []
    monkeypatch.setattr(assinar, "send_to_github", sent.append)
    old, new = tmp_path / "antiga", tmp_path / "nova"
    for folder in (old, new):
        assert assinar.main(["gerar", "--pasta", str(folder)]) == 0
    reserve = assinar.public_text(assinar.load_key(old, "reserva"))
    (new / "principal.dpapi").write_bytes((old / "reserva.dpapi").read_bytes())
    capsys.readouterr()
    assert assinar.main(["gerar", "--pasta", str(new), "--enviar-github"]) == 0
    assert [assinar.public_text(key) for key in sent] == [reserve]
    assert f"principal: {reserve}" in capsys.readouterr().out


# -- código-fonte LGPL ------------------------------------------------------------------
def test_sources_follow_the_lock_and_the_notices():
    fontes.check_versions()
    notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text("utf-8")
    for source in fontes.SOURCES:
        assert source.base.startswith("https://") and source.base in notices
    with pytest.raises(fontes.SourceError, match="shapely"):
        lock = fontes.LOCK.read_text("utf-8").replace("shapely==2.2.0 ", "shapely==2.3.0 ")
        fontes.check_versions(lock)


@pytest.fixture
def package(tmp_path):
    names = (
        "PySide6/Qt6Core.dll",
        "PySide6/MSVCP140_1.dll",
        "PySide6/QtCore.pyd",
        "PySide6/translations/qtbase_pt_BR.qm",
        "shiboken6/Shiboken.pyd",
        "Shapely.libs/geos_c-6dd9fd915eef8a79.dll",
        "Shapely.libs/msvcp140-0fa7eb792d3fbcf2.dll",
    )
    for name in names:
        path = tmp_path / "_internal" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return tmp_path


def test_library_without_source_is_refused(package):
    assert fontes.check_package(package) == 5
    (package / "_internal" / "PySide6" / "Qt6Pdf.dll").touch()
    with pytest.raises(fontes.SourceError, match="Qt6Pdf"):
        fontes.check_package(package)


def test_source_is_kept_only_with_the_right_hash(tmp_path, monkeypatch):
    content = b"fonte"
    source = fontes.Source("https://exemplo/", "a.tar", hashlib.sha256(content).hexdigest(), "")
    monkeypatch.setattr(fontes, "SOURCES", (source,))
    answers = [b"espelho ruim", content]
    fontes.download(tmp_path, lambda _url: answers.pop(0), wait=0)
    assert (tmp_path / "a.tar").read_bytes() == content
    (tmp_path / "a.tar").write_bytes(b"trocado")
    with pytest.raises(fontes.SourceError):
        fontes.check_folder(tmp_path)
    with pytest.raises(fontes.SourceError):
        fontes.download(tmp_path, lambda _url: b"ruim", attempts=2, wait=0)
    assert (tmp_path / "a.tar").read_bytes() == b"trocado"


# -- notas ------------------------------------------------------------------------------
NOTES = """# Featherbox 9.9.9

Resumo curto.
Segunda linha.

## Novidades

- [a](../README.md) [b](x.md) [c](https://c.d)
"""


def test_notes_become_the_summary_and_the_page():
    summary, notes = publicar.split_notes(NOTES)
    assert summary == "Resumo curto.\nSegunda linha.\n"
    page = publicar.release_page(notes, "v9.9.9", 130 * 2**20)
    blob = "https://github.com/JonasaAugusto/multitool/blob/v9.9.9"
    assert f"[a]({blob}/README.md) [b]({blob}/docs/x.md) [c](https://c.d)" in page
    assert "Featherbox-Setup.exe** (130 MB)" in page and "LGPL-2.1" in page


@pytest.mark.parametrize(
    "text",
    [
        "Sem título\n",
        "# T\n\n## Direto\n",
        "# T\n\n1\n2\n3\n4\n5\n\n## A\n",
        f"# T\n\n{'x' * 281}\n",
        "# T\n\nResumo.\n\n> **Ainda não publicada.**\n",
    ],
)
def test_notes_not_ready_are_refused(text):
    with pytest.raises(publicar.PublishError):
        publicar.split_notes(text)


# -- GitHub de mentira ---------------------------------------------------------------------
class FakeGitHub:
    """Guarda releases na memória; ``fail`` escolhe o pedido que falha."""

    def __init__(self) -> None:
        self.releases: dict[int, dict] = {}
        self.tags: list[str] = []
        self.main, self.ci = COMMIT, "success"
        self.fail = ""
        self.calls: list[str] = []
        self.tokens: set[tuple[str, str | None]] = set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _run(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.answer(self, body)

            do_GET = do_POST = do_PATCH = do_DELETE = _run

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def latest(self) -> dict | None:
        public = [r for r in self.releases.values() if not r["draft"]]
        return max(public, key=lambda r: r["order"], default=None)

    def add(self, tag: str, *, draft: bool = False, files: dict[str, bytes] | None = None) -> dict:
        number = len(self.releases) + 1
        release = {"id": number, "tag_name": tag, "draft": draft, "order": number}
        release |= {"files": dict(files or {}), "upload_url": f"{self.url}/up/{number}{{?name}}"}
        self.releases[number] = release
        if not draft:
            self.tags.append(tag)
        return release

    def answer(self, request, body: bytes) -> None:
        url = urlsplit(request.path)
        path = url.path.removeprefix("/repos/JonasaAugusto/multitool")
        call = f"{request.command} {path}"
        self.calls.append(call)
        self.tokens.add((path.split("/")[1], request.headers.get("Authorization")))

        def send(content, code=200, location=None):
            data = (
                content if isinstance(content, bytes) else json.dumps(content, default=len).encode()
            )
            request.send_response(code)
            if location:
                request.send_header("Location", location)
            request.send_header("Content-Length", str(len(data)))
            request.end_headers()
            request.wfile.write(data)

        if self.fail and re.fullmatch(self.fail, call):
            return send(b"", 500)
        parts = path.strip("/").split("/")
        release = (
            self.releases.get(int(parts[1])) if len(parts) > 1 and parts[1].isdigit() else None
        )
        match [request.command, *parts]:
            case ["GET", "git", "ref", "heads", "main"]:
                send({"object": {"sha": self.main}})
            case ["GET", "git", "matching-refs", "tags", tag]:
                send([{"ref": f"refs/tags/{t}"} for t in self.tags if t.startswith(tag)])
            case ["GET", "actions", *_]:
                send({"workflow_runs": [{"conclusion": self.ci}] if self.ci else []})
            case ["GET", "releases"]:
                send(list(self.releases.values()) if "page=1" in url.query else [])
            case ["POST", "releases"]:
                data = json.loads(body)
                assert data["draft"] is True and data["target_commitish"] == COMMIT
                send(self.add(data["tag_name"], draft=True), 201)
            case ["POST", "up", _]:
                release = self.releases[int(parts[1])]
                release["files"][parse_qs(url.query)["name"][0]] = body
                send({}, 201)
            case ["GET", "releases", _, "assets"]:
                names = release["files"]
                send([{"name": n, "url": f"{self.url}/asset/{parts[1]}/{n}"} for n in names])
            case ["GET", "asset", _, _]:
                send(b"", 302, f"{self.url}/storage/{parts[1]}/{parts[2]}")
            case ["GET", "storage", _, name]:
                send(self.releases[int(parts[1])]["files"][name])
            case ["GET", "releases", _]:
                send(release)
            case ["DELETE", "releases", _]:
                del self.releases[release["id"]]
                send(b"", 204)
            case ["PATCH", "releases", _]:
                data = json.loads(body)
                release["draft"] = data["draft"]
                if not data["draft"]:
                    assert data["make_latest"] == "true"
                    self.tags.append(release["tag_name"])
                    self.published = set(release["files"])
                if self.fail == "resposta perdida":
                    return send(b"", 502)
                send(release)
            case ["GET", "latest", "download", name]:
                latest = self.latest()
                send(latest["files"][name] if latest else b"", 200 if latest else 404)
            case _:
                send(b"", 404)


@pytest.fixture
def fake(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(update_source, "PAGE_URL", f"{fake.url}/latest")
    monkeypatch.setattr(update_source, "LATEST_URL", f"{fake.url}/latest/download/latest.json")
    monkeypatch.setattr(publicar.time, "sleep", lambda _s: None)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def github(fake):
    return publicar.GitHub("token-inventado", fake.url)


@pytest.fixture
def keys(monkeypatch):
    pair = [Ed25519PrivateKey.generate() for _ in range(2)]
    monkeypatch.setattr(update_source, "PUBLIC_KEYS", tuple(map(assinar.public_text, pair)))
    return pair


@pytest.fixture
def folder(tmp_path, monkeypatch, keys):
    """O que o trabalho publicar tem depois de assinar, com fontes de mentira."""
    folder = tmp_path / "versao"
    folder.mkdir()
    content = b"codigo-fonte"
    source = fontes.Source("https://x/", "geos.tar", hashlib.sha256(content).hexdigest(), "")
    monkeypatch.setattr(fontes, "SOURCES", (source,))
    (folder / "geos.tar").write_bytes(content)
    (folder / publicar.INSTALLER).write_bytes(os.urandom(200_000))
    (tmp_path / "resumo.txt").write_text("Resumo.", "utf-8")
    secret = base64.b64encode(keys[0].private_bytes_raw()).decode()
    monkeypatch.setenv("FEATHERBOX_SIGNING_KEY", secret)
    command = ["latest", "--instalador", str(folder / publicar.INSTALLER), "--versao", "0.3.0"]
    command += ["--notas", str(tmp_path / "resumo.txt"), "--tamanho-instalado", "500"]
    assert assinar.main([*command, "--saida", str(folder / "latest.json")]) == 0
    monkeypatch.delenv("FEATHERBOX_SIGNING_KEY")
    return folder


def publish(github, folder, tag="v0.3.0"):
    publicar.publish(github, tag, COMMIT, folder, "página", publicar.verify_signed)


OLD = {"latest.json": b"antigo", "Featherbox-Setup.exe": b"antigo"}


def test_everything_is_there_before_the_version_shows_up(fake, github, folder):
    fake.add("v0.2.9", files=OLD)
    publish(github, folder)
    release = fake.latest()
    assert release["tag_name"] == "v0.3.0"
    assert fake.published == {"geos.tar", "latest.json", "Featherbox-Setup.exe", "SHA256SUMS.txt"}
    sums = release["files"]["SHA256SUMS.txt"].decode()
    for name, content in release["files"].items():
        if name != "SHA256SUMS.txt":
            assert f"{hashlib.sha256(content).hexdigest()}  {name}\n" in sums
    # O token não segue para o servidor de arquivos nem para os endereços públicos.
    assert ("storage", None) in fake.tokens and ("latest", None) in fake.tokens
    assert {t for p, t in fake.tokens if p in ("storage", "latest")} == {None}


@pytest.mark.parametrize("fail", [r"POST /up/2", r"GET /releases/2/assets", r"PATCH .*"])
def test_failure_before_publishing_removes_only_the_new_draft(fake, github, folder, fail):
    old = fake.add("v0.2.9", files=OLD)
    fake.fail = fail
    with pytest.raises(OSError):
        publish(github, folder)
    assert list(fake.releases.values()) == [old] and fake.latest() is old
    assert fake.tags == ["v0.2.9"]


def test_changed_upload_is_never_published(fake, github, folder, monkeypatch):
    upload = publicar.GitHub.upload

    def spoiled(self, release, path):
        upload(self, release, path)
        fake.releases[release["id"]]["files"][path.name] += b"!"

    monkeypatch.setattr(publicar.GitHub, "upload", spoiled)
    with pytest.raises(publicar.PublishError, match="chegou diferente"):
        publish(github, folder)
    assert not fake.releases and not fake.tags


def test_lost_answer_does_not_delete_what_was_published(fake, github, folder):
    fake.fail = "resposta perdida"
    with pytest.raises(OSError):
        publish(github, folder)
    assert fake.latest()["tag_name"] == "v0.3.0"


def test_wrong_public_content_goes_back_to_draft(fake, github, folder, monkeypatch):
    old = fake.add("v0.2.9", files=OLD)
    monkeypatch.setattr(publicar, "check_public", lambda _folder: False)
    with pytest.raises(publicar.PublishError, match="voltou a ser rascunho"):
        publish(github, folder)
    assert fake.latest() is old


def test_silent_public_address_keeps_the_release(fake, github, folder):
    fake.fail = r"GET /latest/.*"
    with pytest.raises(publicar.PublishError, match="não responderam"):
        publish(github, folder)
    assert fake.latest()["tag_name"] == "v0.3.0"


@pytest.mark.parametrize("change", ["instalador", "versão", "fonte", "sobra", "assinatura"])
def test_wrong_folder_does_not_reach_github(fake, github, folder, monkeypatch, change):
    tag = "v0.3.0"
    if change == "instalador":
        (folder / publicar.INSTALLER).write_bytes(b"outro")
    elif change == "versão":
        tag = "v0.3.1"
    elif change == "fonte":
        (folder / "geos.tar").write_bytes(b"outra")
    elif change == "sobra":
        (folder / "segredo.txt").touch()
    else:
        other = assinar.public_text(Ed25519PrivateKey.generate())
        monkeypatch.setattr(update_source, "PUBLIC_KEYS", (other,))
    with pytest.raises(Exception, match="."):
        publish(github, folder, tag)
    assert not fake.calls


@pytest.mark.parametrize(
    ("tag", "draft"), [("v0.3.0", False), ("v0.3.0", True), ("v0.10.0", False)]
)
def test_version_is_never_repeated_or_lowered(fake, github, folder, tag, draft):
    fake.add(tag, draft=draft)
    with pytest.raises(publicar.PublishError):
        publish(github, folder)
    assert len(fake.releases) == 1


# -- antes de montar --------------------------------------------------------------------------
@pytest.fixture
def ready(monkeypatch, tmp_path, keys):
    (tmp_path / "NOTAS.md").write_text(NOTES, "utf-8")
    monkeypatch.setattr(publicar, "code_version", lambda: "0.3.0")
    monkeypatch.setattr(publicar, "notes_file", lambda _version: tmp_path / "NOTAS.md")
    return {
        "GITHUB_REPOSITORY": "JonasaAugusto/multitool",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": COMMIT,
    }


def test_ready_version_passes(github, ready):
    publicar.check_before(github, "v0.3.0", ready)


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("branch", "branch main"),
        ("fork", "branch main"),
        ("tag", "a tag diz"),
        ("uma chave", "duas chaves"),
        ("chave repetida", "duas chaves"),
        ("CI", "CI deste commit"),
        ("sem CI", "CI deste commit"),
        ("commit novo", "mais novo"),
        ("tag existe", "já existe"),
        ("sem notas", "falta docs"),
    ],
)
def test_what_is_missing_stops_before_building(
    fake, github, ready, monkeypatch, tmp_path, problem, message
):
    key = update_source.PUBLIC_KEYS[0]
    tag = "v0.3.1" if problem == "tag" else "v0.3.0"
    if problem == "branch":
        ready["GITHUB_REF"] = "refs/heads/outra"
    elif problem == "fork":
        ready["GITHUB_REPOSITORY"] = "alguem/multitool"
    elif problem == "uma chave":
        monkeypatch.setattr(update_source, "PUBLIC_KEYS", (key,))
    elif problem == "chave repetida":
        monkeypatch.setattr(update_source, "PUBLIC_KEYS", (key, key))
    elif problem in ("CI", "sem CI"):
        fake.ci = "failure" if problem == "CI" else None
    elif problem == "commit novo":
        fake.main = "b" * 40
    elif problem == "tag existe":
        fake.tags.append("v0.3.0")
    elif problem == "sem notas":
        (tmp_path / "NOTAS.md").unlink()
    with pytest.raises(publicar.PublishError, match=f"(?i){message}"):
        publicar.check_before(github, tag, ready)


@pytest.mark.parametrize("tag", ["", "0.3.0", "v0.3", "v0.3.0; rm -rf /", "v0.3.0\n", "v00.3.0"])
def test_strange_tag_is_refused(monkeypatch, capsys, tag):
    monkeypatch.setenv("RELEASE_TAG", tag)
    monkeypatch.setenv("GH_TOKEN", "segredo-inventado")
    assert publicar.main(["antes"]) == 1
    assert "segredo-inventado" not in "".join(capsys.readouterr())
