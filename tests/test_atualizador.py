"""Atualizador sem tela e sem internet: rede simulada, ou servidor em 127.0.0.1."""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import json
import os
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from featherbox.core import update_manifest, update_source
from featherbox.services import updater as module
from featherbox.services.updater import FAILED, Updater, installed_root, installer_environment
from featherbox_kit.programs import ProgramError

windows = pytest.mark.skipif(os.name != "nt", reason="tranca de arquivo do Windows")
KEY = Ed25519PrivateKey.generate()
BODY = b"MZ" + bytes(range(256)) * 4000


def latest(version="0.3.0", body=BODY, key=KEY, **package) -> bytes:
    data = {
        "format": 1,
        "version": version,
        "notes": "## Novidades\n- Ações",
        "pub_date": "2026-12-26T12:00:00Z",
        "platforms": {
            update_manifest.PLATFORM: {
                "url": update_manifest.installer_url(version),
                "size": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "installed_size": 5000,
                **package,
            }
        },
    }
    data["signature"] = base64.b64encode(key.sign(update_manifest.signed_bytes(data))).decode()
    return json.dumps(data).encode()


class Chunks(httpx.SyncByteStream):
    """Corpo sem Content-Length, em blocos."""

    def __init__(self, blocks) -> None:
        self.blocks = blocks

    def __iter__(self):
        yield from self.blocks


def whole(content: bytes) -> httpx.Response:
    """Resposta com Content-Length que, como na rede, só é lida em blocos."""
    size = {"content-length": str(len(content))}
    return httpx.Response(200, headers=size, stream=Chunks([content]))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Site falso e atualizador instalado. ``site`` troca as respostas."""
    root = tmp_path / "Programs" / "Featherbox"
    root.mkdir(parents=True)
    site = SimpleNamespace(latest=latest(), installer=BODY, asked=[], routes={})

    def handler(request: httpx.Request) -> httpx.Response:
        address = str(request.url)
        site.asked.append(address)
        if address in site.routes:
            answer = site.routes[address]
        else:
            answer = site.latest if address == update_source.LATEST_URL else site.installer
        if callable(answer):
            answer = answer()
        if isinstance(answer, httpx.Response):
            return answer
        return whole(answer)

    monkeypatch.setattr(
        module, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr(
        update_source,
        "PUBLIC_KEYS",
        (base64.b64encode(KEY.public_key().public_bytes_raw()).decode(),),
    )
    monkeypatch.setattr(module, "BUSY_INTERVAL", 0.05)
    monkeypatch.setattr(module, "_TICK", 0.01)
    opened, closed, states = [], [], []

    def start(program, arguments, env, cwd):
        opened.append((Path(program), Path(program).read_bytes(), arguments, env, cwd))
        return 1

    monkeypatch.setattr(module, "start_detached", start)
    app = Updater(root, "0.2.0", True, lambda: closed.append(1), lambda: "")
    app.changed.subscribe(states.append)
    return SimpleNamespace(
        root=root, site=site, app=app, opened=opened, closed=closed, states=states
    )


def leftovers(world) -> list[str]:
    folder = world.root / module.FOLDER
    return [p.name for p in folder.rglob("*")] if folder.exists() else []


def kinds(world) -> list[str]:
    names = [state.kind for state in world.states]
    return [name for i, name in enumerate(names) if i == 0 or names[i - 1] != name]


def check(world, manual=False):
    asyncio.run(world.app.check(manual))
    return world.app.state


def install(world):
    async def both():
        await world.app.check(False)
        await world.app.install()

    asyncio.run(both())
    return world.app.state


def assert_refused(world, message=FAILED):
    state = world.app.state
    assert (state.kind, state.version, state.message) == ("failed", "0.3.0", message)
    assert world.opened == [] and world.closed == [] and leftovers(world) == []


# -- procura -------------------------------------------------------------------
def test_newer_version_is_offered(world):
    state = check(world)
    assert (state.kind, state.version, state.notes) == ("available", "0.3.0", "Novidades\nAções")
    assert kinds(world) == ["checking", "available"]
    assert world.site.asked == [update_source.LATEST_URL] and leftovers(world) == []


@pytest.mark.parametrize("version", ["0.2.0", "0.1.9", "0.0.99"])
def test_same_or_older_version_is_not_offered_even_when_signed(world, version):
    world.site.latest = latest(version)
    assert install(world).kind == "none"
    assert world.site.asked == [update_source.LATEST_URL] and world.opened == []


@pytest.mark.parametrize(
    "content",
    [
        latest(key=Ed25519PrivateKey.generate()),
        latest().replace(b"0.3.0", b"0.4.0"),
        latest(url="https://github.com/outro/multitool/releases/download/v0.3.0/x.exe"),
        b"<html>Entre na rede do hotel</html>",
        b" " * (update_manifest.MAX_MANIFEST + 1),
    ],
    ids=["chave", "campo", "url", "html", "enorme"],
)
def test_untrusted_manifest_is_an_error(world, content):
    world.site.latest = content
    state = install(world)
    assert state.kind == "check_error" and state.message
    assert len(world.site.asked) == 1 and world.opened == []


def test_endless_manifest_stops_at_the_limit(world):
    read = []

    def endless():
        while True:
            read.append(1)
            yield b" " * 1024

    world.site.latest = httpx.Response(200, stream=Chunks(endless()))
    assert check(world).kind == "check_error"
    assert len(read) < 200


def test_no_release_yet_and_no_network(world):
    world.site.latest = httpx.Response(404)
    state = check(world)
    assert (state.kind, state.manual) == ("check_error", False)
    state = check(world, manual=True)
    assert (state.message, state.manual) == (module.NOT_PUBLISHED, True)

    def offline():
        raise httpx.ConnectError("sem rede")

    world.site.latest = offline
    assert check(world, manual=True).message == module.CHECK_FAILED


def test_automatic_failure_keeps_the_known_version(world):
    check(world)
    world.site.latest = httpx.Response(500)
    assert check(world).kind == "available"
    assert check(world, manual=True).kind == "check_error"


@pytest.mark.parametrize(
    "target",
    [
        "http://github.com/x",
        "https://exemplo.com/x",
        "https://github.com.exemplo.com/x",
        "https://falsogithubusercontent.com/x",
        "https://usuario:senha@github.com/x",
        "https://github.com:8443/x",
        "https://127.0.0.1/x",
        "https://192.168.0.1/x",
        "https://[::1]/x",
        "//10.0.0.1/x",
        "file:///C:/x",
    ],
)
def test_redirect_outside_the_list_is_refused_before_the_request(world, target):
    redirect = httpx.Response(302, headers={"location": target})
    world.site.latest = redirect
    assert check(world, manual=True).kind == "check_error"
    assert world.site.asked == [update_source.LATEST_URL]
    world.site.latest, world.site.installer = latest(), redirect
    install(world)
    assert len(world.site.asked) == 3
    assert_refused(world, world.app.state.message)


def test_redirects_have_a_limit(world):
    places = [f"https://a{i}.githubusercontent.com/x" for i in range(6)]
    for i, place in enumerate(places):
        following = {"location": places[i + 1]} if i < 5 else {}
        world.site.routes[place] = httpx.Response(302, headers=following)
    world.site.routes[places[4]] = latest()  # quinto salto
    world.site.latest = httpx.Response(302, headers={"location": places[0]})
    assert check(world).kind == "available"
    world.site.routes[places[4]] = httpx.Response(302, headers={"location": places[5]})
    world.site.asked.clear()
    assert check(world, manual=True).kind == "check_error"
    assert len(world.site.asked) == 6 and places[5] not in world.site.asked


def test_simultaneous_checks_become_one(world):
    async def both():
        automatic = asyncio.create_task(world.app.check(False))
        await asyncio.sleep(0)
        await world.app.check(True)
        await automatic

    asyncio.run(both())
    assert len(world.site.asked) == 1
    assert world.app.state.manual  # o pedido manual é respondido pela que já corria


def test_copy_without_installer_or_key_never_uses_the_network(world, monkeypatch):
    portable = Updater(world.root, "0.2.0", False, lambda: None, lambda: "")
    assert Updater(None, "0.2.0", True, lambda: None, lambda: "").clean_leftovers() is None
    asyncio.run(portable.check(True))
    asyncio.run(portable.install())
    monkeypatch.setattr(update_source, "PUBLIC_KEYS", ())
    assert check(world, manual=True).kind == "idle"
    assert portable.state.kind == "idle" and world.site.asked == []


# -- download ------------------------------------------------------------------
def test_whole_cycle(world):
    assert install(world).kind == "installing"
    assert kinds(world) == ["checking", "available", "downloading", "installing"]
    ((program, content, arguments, env, cwd),) = world.opened
    assert content == BODY and arguments == ["/PASSIVO"] and cwd == program.parent
    assert program.name == "Featherbox-Setup.exe"
    assert program.parent.parent == world.root / "atualizacao"
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert world.closed == [1]
    asyncio.run(world.app.install())
    asyncio.run(world.app.check(True))
    assert len(world.opened) == 1 and world.closed == [1]


@pytest.mark.parametrize("declared", [True, False])
@pytest.mark.parametrize("content", [BODY + b"x", BODY[:-1], b"", b"x" + BODY[1:]])
def test_wrong_installer_is_refused_and_erased(world, monkeypatch, content, declared):
    # recusado antes de ganhar o nome .exe
    monkeypatch.setattr(module, "_open_locked", lambda _p: pytest.fail("virou executável"))
    world.site.installer = lambda: (
        whole(content) if declared else httpx.Response(200, stream=Chunks([content]))
    )
    install(world)
    assert_refused(world)


def test_endless_installer_stops_at_the_signed_size(world):
    read = []

    def endless():
        while True:
            read.append(1)
            yield b"x" * 65536

    world.site.installer = httpx.Response(200, stream=Chunks(endless()))
    install(world)
    assert_refused(world)
    assert len(read) * 65536 < len(BODY) + 512 * 1024


def test_broken_connection_never_leaves_an_executable(world):
    seen = []

    def broken():
        yield BODY[: len(BODY) // 2] * 1
        yield b"y" * 300_000
        seen.extend(leftovers(world))  # o que uma queda de energia aqui deixaria no disco
        raise httpx.ReadError("caiu")

    world.site.installer = httpx.Response(200, stream=Chunks(broken()))
    install(world)
    assert_refused(world)
    assert "baixando.part" in seen and not [n for n in seen if n.endswith(".exe")]


def test_progress_only_grows(world):
    def slow():
        for start in range(0, len(BODY), 100_000):
            yield BODY[start : start + 100_000]
            time.sleep(0.03)

    world.site.installer = httpx.Response(200, stream=Chunks(slow()))
    install(world)
    percents = [s.percent for s in world.states if s.kind == "downloading"]
    assert len(percents) > 2 and percents == sorted(percents) and percents[-1] <= 100


def test_cancel_during_a_stalled_download(world, monkeypatch):
    monkeypatch.setattr(module, "_GRACE", 0.05)
    release, done = threading.Event(), threading.Event()

    def stalled():
        yield BODY[:300_000]
        release.wait(60)
        yield BODY[300_000:]

    world.site.installer = httpx.Response(200, stream=Chunks(stalled()))
    real = module._remove
    monkeypatch.setattr(module, "_remove", lambda folder: (real(folder), done.set()))

    async def scenario():
        await world.app.check()
        task = asyncio.create_task(world.app.install())
        while "baixando.part" not in leftovers(world):
            await asyncio.sleep(0.01)
        world.app.cancel()
        await task  # volta sem esperar a rede
        assert not release.is_set() and world.app.state.kind == "available"
        release.set()
        while not done.is_set():
            await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert leftovers(world) == [] and world.opened == [] and world.closed == []


def test_package_ready_after_the_cancel_is_erased(world, monkeypatch):
    """O download termina no mesmo instante do cancelamento."""
    real = module._fetch_installer

    def fetch(root, release, cancel, progress):
        package = real(root, release, cancel, progress)
        cancel.set()
        return package

    monkeypatch.setattr(module, "_fetch_installer", fetch)
    assert install(world).kind == "available"
    assert leftovers(world) == [] and world.opened == []


def test_app_closing_during_the_download(world):
    async def scenario():
        await world.app.check()
        task = asyncio.create_task(world.app.install())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        while leftovers(world):
            await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert world.opened == [] and world.closed == []


def test_missing_space_is_told_before_the_download(world, monkeypatch):
    needed = len(BODY) + 5000 + 200 * 1024**2
    free = needed - 3 * 1024**2
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _p: SimpleNamespace(free=free))
    install(world)
    assert "Faltam 3 MB" in world.app.state.message
    assert_refused(world, world.app.state.message)
    assert len(world.site.asked) == 1


def test_simultaneous_installs_become_one(world):
    async def both():
        await world.app.check()
        await asyncio.gather(world.app.install(), world.app.install(), world.app.check(True))

    asyncio.run(both())
    assert len(world.opened) == 1 and world.closed == [1] and len(world.site.asked) == 2


def test_failure_can_be_tried_again(world):
    world.site.installer = BODY[:-1]
    assert install(world).kind == "failed"
    world.site.installer = BODY
    asyncio.run(world.app.install())
    assert world.app.state.kind == "installing"


# -- espera e entrega ----------------------------------------------------------
def test_waits_for_the_work_in_progress(world):
    answers = ["Transcrevendo", "Transcrevendo", "Backup", "", "nunca"]
    world.app._busy = lambda: answers.pop(0)
    assert install(world).kind == "installing"
    waiting = [s.message for s in world.states if s.kind == "waiting"]
    assert waiting == ["Transcrevendo", "Backup"] and answers == ["nunca"]


def test_cancel_while_waiting_keeps_the_version(world):
    world.app._busy = lambda: "Transcrevendo"

    def listen(state):
        if state.kind == "waiting":
            assert world.opened == []
            world.app.cancel()

    world.app.changed.subscribe(listen)
    assert install(world).kind == "available"
    assert world.opened == [] and world.closed == [] and leftovers(world) == []


def test_installer_that_does_not_open(world, monkeypatch):
    def refuse(*_arguments):
        raise ProgramError("Não foi possível abrir.")

    monkeypatch.setattr(module, "start_detached", refuse)
    install(world)
    assert_refused(world)
    assert world.app.clean_leftovers() is None


@windows
def test_checked_file_cannot_be_changed_before_it_runs(world):
    refused = []

    def attack():
        (program,) = world.root.rglob("*.exe")
        attempts = (
            lambda: program.write_bytes(b"MZ outro"),
            lambda: program.unlink(),
            lambda: program.rename(program.with_name("a.exe")),
            lambda: program.parent.rename(program.parent.with_name("a")),
        )
        for attempt in attempts:
            with pytest.raises(PermissionError):
                attempt()
            refused.append(1)
        return ""

    world.app._busy = attack
    assert install(world).kind == "installing"
    assert len(refused) == 4 and world.opened[0][1] == BODY


@pytest.mark.parametrize("content", [b"MZ outro", b"x" + BODY[1:], BODY + b"x"])
def test_file_changed_before_the_lock_fails_the_check(world, monkeypatch, content):
    real = module._open_locked

    def swapped(path):
        path.write_bytes(content)
        return real(path)

    monkeypatch.setattr(module, "_open_locked", swapped)
    install(world)
    assert_refused(world)


@windows
def test_real_program_opens_while_locked(world, monkeypatch):
    """A tranca não impede o Windows de executar o próprio arquivo."""
    from featherbox_kit.programs import start_detached

    tool = Path(os.environ["SystemRoot"]) / "System32" / "where.exe"  # sai na hora, sem janela
    world.site.installer = tool.read_bytes()
    world.site.latest = latest(body=world.site.installer)
    pids = []
    monkeypatch.setattr(module, "start_detached", lambda *a: pids.append(start_detached(*a)))
    assert install(world).kind == "installing"
    assert pids[0] > 0 and world.closed == [1]


def test_environment_without_the_marks_of_the_package(monkeypatch, tmp_path):
    bundle = tmp_path / "app" / "_internal"
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    neighbour = str(tmp_path / "app" / "_internal2")
    env = installer_environment(
        {
            "_PYI_ARCHIVE_FILE": "x",
            "_PYI_PARENT_PROCESS_LEVEL": "1",
            "QT_PLUGIN_PATH": str(bundle / "plugins"),
            "Path": os.pathsep.join([str(bundle), str(bundle / "bin"), neighbour, "C:\\Windows"]),
            "LOCALAPPDATA": "C:\\dados",
        }
    )
    assert env == {
        "Path": os.pathsep.join([neighbour, "C:\\Windows"]),
        "LOCALAPPDATA": "C:\\dados",
        "PYINSTALLER_RESET_ENVIRONMENT": "1",
    }


# -- abertura seguinte ---------------------------------------------------------
def test_next_start_knows_the_expected_version_and_cleans(world):
    install(world)
    (world.root / "app").mkdir()
    assert world.app.clean_leftovers() == "0.3.0"
    assert [p.name for p in world.root.iterdir()] == ["app"]
    assert world.app.clean_leftovers() is None


@pytest.mark.parametrize("content", [b"", b"\xff", b"0.3", b"0.3.0" * 100])
def test_strange_expected_version_is_ignored(world, content):
    folder = world.root / module.FOLDER
    folder.mkdir()
    (folder / module.EXPECTED).write_bytes(content)
    assert world.app.clean_leftovers() is None and not folder.exists()


@windows
@pytest.mark.parametrize("inside", [True, False])
def test_junction_is_never_followed(world, tmp_path, inside):
    precious = tmp_path / "documentos"
    precious.mkdir()
    (precious / "a.txt").write_text("a")
    folder = world.root / module.FOLDER
    if inside:
        folder.mkdir()
    link = folder / "x" if inside else folder
    subprocess.run(["cmd", "/c", "mklink", "/J", link, precious], check=True, capture_output=True)
    if not inside:
        install(world)
        assert world.app.state.kind == "failed" and world.opened == []
    world.app.clean_leftovers()
    assert not folder.exists() and (precious / "a.txt").read_text() == "a"
    assert [p.name for p in precious.iterdir()] == ["a.txt"]


def test_installed_root(tmp_path, monkeypatch):
    assert installed_root() is None  # código-fonte
    program = tmp_path / "app" / "Featherbox.exe"
    program.parent.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(program))
    assert installed_root() is None  # pasta portátil
    mark = tmp_path / "instalado.json"
    for text in ("", "[]", '{"format": 2, "version": "0.3.0"}', '{"format": 1, "version": "x"}'):
        mark.write_text(text)
        assert installed_root() is None
    mark.write_text('{"format": 1, "version": "0.3.0"}')
    assert installed_root() == tmp_path.resolve()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "outra" / "Featherbox.exe"))
    assert installed_root() is None


# -- cliente de verdade --------------------------------------------------------
def test_real_client_with_a_local_server(world, monkeypatch, tmp_path):
    """Os pedidos que saem não levam versão, computador, nem cookie."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(dict(self.headers))
            body = {"/latest.json": latest(), "/x": BODY}.get(self.path)
            self.send_response(200 if body else 302)
            self.send_header("Set-Cookie", "visita=1; Path=/")
            self.send_header("Content-Length", str(len(body or b"")))
            if not body:
                self.send_header("Location", "/x")
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *_arguments):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    monkeypatch.undo()  # volta o cliente e as constantes de verdade
    monkeypatch.setattr(ssl, "SSLContext", ssl.SSLContext)  # o cliente troca; devolve no fim
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "nao-existe.pem"))  # é ignorado
    monkeypatch.setattr("urllib.request.getproxies", dict)
    public = base64.b64encode(KEY.public_key().public_bytes_raw()).decode()
    for name, value in {
        "SCHEME": "http",
        "HOSTS": ("127.0.0.1",),
        "LATEST_URL": base + "latest.json",
        "DOWNLOAD_PREFIX": base,
        "PUBLIC_KEYS": (public,),
    }.items():
        monkeypatch.setattr(update_source, name, value)
    opened = []
    monkeypatch.setattr(module, "start_detached", lambda *a: opened.append(a))
    try:
        assert install(world).kind == "installing"
    finally:
        server.shutdown()
        server.server_close()
    assert len(opened) == 1 and len(received) == 3
    for headers in received:
        assert headers["User-Agent"] == "Featherbox" and headers["Accept-Encoding"] == "identity"
        assert set(headers) == {"Host", "Accept", "Accept-Encoding", "Connection", "User-Agent"}


def test_module_has_no_qt_and_no_test_switch():
    tree = ast.parse(Path(module.__file__).read_text("utf-8"))
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    imported = [
        ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)
    ]
    assert not [line for line in imported if "PySide" in line or "featherbox.ui" in line]
    environ = [n for n in ast.walk(tree) if ast.unparse(n) == "os.environ"]
    assert len(environ) == 1 and "getenv" not in names  # só o ambiente entregue ao instalador
