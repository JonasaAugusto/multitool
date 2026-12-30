"""Prova da atualização com executáveis de verdade, um servidor local e dados inventados.

    python scripts/provar_atualizacao.py preparar --base BASE --commit HASH --nsis PASTA
    python scripts/provar_atualizacao.py casos    --base BASE [--so NOME ...]
    python scripts/provar_atualizacao.py antiga   --base BASE --antigo CLONE_DO_92efbb8

``preparar`` clona o commit duas vezes (versões 9.0.0 e 9.0.1) e muda só os clones: o número, os
endereços de ``update_source.py`` e o ``launcher.py``, que aceita a atualização no lugar do clique.
Os instaladores são da compilação de TESTE. Tudo abre por ``executavel.opened``, noutra área de
trabalho, e o instalador, sem janela. A chave que assina nasce a cada rodada e fica na memória.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import winreg
from collections.abc import Callable
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VERSIONS = {"a": "9.0.0", "b": "9.0.1"}
BUILD_ID = "prova12"
KEY = rf"Software\Featherbox-Teste-{BUILD_ID}"
INSTALLER = "Featherbox-Setup.exe"

SOURCE_PATCH = """

# -- só neste clone de prova --
import os as _os  # noqa: E402

SCHEME = "http"
HOSTS = ("127.0.0.1",)
PAGE_URL = _os.environ.get("PROVA_URL", "http://127.0.0.1:9")
LATEST_URL = f"{PAGE_URL}/latest.json"
DOWNLOAD_PREFIX = f"{PAGE_URL}/download/"
PUBLIC_KEYS = tuple(filter(None, _os.environ.get("PROVA_PUBLICA", "").split(",")))
"""

LAUNCHER_PATCH = '''
import os


def _prova():
    """Só neste clone: aceita a atualização sem clique e anota o que acontece."""
    import asyncio
    import time

    from featherbox import __version__
    from featherbox.services import updater

    root, diary = os.environ["PROVA_RAIZ"], os.environ["PROVA_DIARIO"]

    def note(text):
        with open(diary, "a", encoding="utf-8") as file:
            file.write(f"{time.time():.2f} {__version__} {text}\\n")

    note("inicio")
    start, init = updater.start_detached, updater.Updater.__init__

    def quiet(program, arguments=(), env=None, cwd=None):
        # O instalador de TESTE exige a pasta, por último e sem aspas; /S tira a janela.
        note("instalador")
        return start(program, [*arguments, "/S", *f"/D={root}".split(" ")], env, cwd)

    def patched(self, folder, current, installed, launch, busy):
        until = time.time() + float(os.environ.get("PROVA_OCUPADO", "0"))
        tried = []

        def work():
            return "Tarefa inventada" if time.time() < until else busy()

        def changed(state):
            note(f"estado {state.kind} {state.version}".strip())
            if state.kind == "available" and not tried:
                tried.append(1)
                loop = asyncio.get_event_loop()
                loop.call_later(0.5, lambda: loop.create_task(self.install()))

        init(self, folder, current, installed, launch, work)
        self.changed.subscribe(changed)

    updater.start_detached, updater.Updater.__init__ = quiet, patched


if __name__ == "__main__" and "PROVA_RAIZ" in os.environ and len(sys.argv) == 1:
    _prova()
'''


class ProofError(Exception):
    pass


def _executavel():
    from scripts import executavel

    return executavel


# -- clones ------------------------------------------------------------------------
def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), *arguments], check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()


def check_base(base: Path) -> Path:
    base = base.resolve()
    _executavel().refuse_real_data(base)
    if not base.name.startswith("featherbox-fase12") or ROOT.is_relative_to(base):
        raise ProofError("A base precisa ser uma pasta featherbox-fase12, fora deste repositório.")
    return base


def check_clone(clone: Path, base: Path) -> None:
    if not clone.resolve().is_relative_to(base) or not (clone / ".git").is_dir():
        raise ProofError("Só um clone dentro da base pode ser mudado.")
    if git(clone, "remote"):
        raise ProofError("O clone tem um remoto: tire-o antes, para nada daqui ser enviado.")


def patch_clone(clone: Path, base: Path, version: str) -> None:
    """Muda exatamente quatro arquivos, e só num clone sem remoto."""
    check_clone(clone, base)

    def change(name: str, edit: Callable[[str], str]) -> None:
        path = clone / name
        text = path.read_text("utf-8")
        changed = edit(text)
        if changed == text:
            raise ProofError(f"{name} não tem o formato esperado.")
        path.write_text(changed, "utf-8", newline="\n")

    change(
        "featherbox/__init__.py",
        lambda t: re.sub(r'^__version__ = ".*"', f'__version__ = "{version}"', t, flags=re.M),
    )
    change(
        "pyproject.toml",
        lambda t: re.sub(r'^version = ".*"', f'version = "{version}"', t, count=1, flags=re.M),
    )
    change("featherbox/core/update_source.py", lambda t: t + SOURCE_PATCH)
    change(
        "packaging/launcher.py",
        lambda t: t.replace(
            '\nif __name__ == "__main__":', LAUNCHER_PATCH + '\nif __name__ == "__main__":', 1
        ),
    )
    if len(git(clone, "status", "--porcelain", "-uno").splitlines()) != 4:
        raise ProofError("O clone tem mudanças que não são desta prova.")


def _run(command: list[str], cwd: Path, log: Path) -> str:
    """Roda sem janela e em prioridade baixa; a saída fica em ``log``."""
    flags = subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS
    with log.open("ab") as file:
        start = file.tell()
        code = subprocess.run(command, cwd=cwd, stdout=file, stderr=file, creationflags=flags)
    if code.returncode:
        raise ProofError(f"{Path(command[0]).name} falhou; veja {log}.")
    return log.read_bytes()[start:].decode("utf-8", "replace")


def _powershell(script: Path, *arguments: str) -> list[str]:
    head = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]
    return [*head, str(script), *arguments]


def _installer(clone: Path, package: Path, output: Path, nsis: Path, log: Path) -> dict[str, Any]:
    script = clone / "scripts" / "instalador.ps1"
    options = ["-Pacote", str(package), "-Saida", str(output), "-Teste", BUILD_ID]
    text = _run(_powershell(script, *options, "-Nsis", str(nsis)), clone, log)
    return json.loads(next(x for x in reversed(text.splitlines()) if x.startswith("{")))


def prepare(base: Path, commit: str, nsis: Path) -> None:
    base.mkdir(exist_ok=True)
    (base / "provas").mkdir(exist_ok=True)
    log = base / "provas" / "preparar.log"
    result: dict[str, Any] = {"commit": git(ROOT, "rev-parse", f"{commit}^{{commit}}")}
    python = base / "venv" / "Scripts" / "python.exe"
    if not python.is_file():
        raise ProofError(f"Crie antes o ambiente do lock em {base / 'venv'}.")
    for name, version in VERSIONS.items():
        clone = base / name
        if clone.exists():
            check_clone(clone, base)
            shutil.rmtree(clone, onexc=_writable)
        git(ROOT, "clone", "--quiet", "--no-hardlinks", str(ROOT), str(clone))
        git(clone, "checkout", "--quiet", "--detach", result["commit"])
        git(clone, "remote", "remove", "origin")
        patch_clone(clone, base, version)
        build = clone / "scripts" / "build.ps1"
        _run(_powershell(build, "-SkipSelfTest", "-Python", str(python)), clone, log)
        shutil.rmtree(clone / "build", ignore_errors=True)
        package = clone / "dist" / "Featherbox"
        result[name] = _installer(clone, package, base / f"setup-{name}", nsis, log)
        print(name, json.dumps(result[name]), flush=True)
    # A 9.0.1 com uma parte essencial faltando: a conferência do instalador a recusa.
    broken = base / "pacote-ruim"
    shutil.rmtree(broken, ignore_errors=True)
    shutil.copytree(base / "b" / "dist" / "Featherbox", broken, copy_function=os.link)
    (broken / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll").unlink()
    result["ruim"] = _installer(base / "b", broken, base / "setup-ruim", nsis, log)
    shutil.rmtree(broken)
    (base / "pacotes.json").write_text(json.dumps(result, indent=2), "utf-8")
    print("Prontos:", base / "pacotes.json")


def _writable(function, path, _error) -> None:
    os.chmod(path, 0o700)  # o git deixa os objetos só para leitura
    function(path)


# -- servidor -----------------------------------------------------------------------
class Server:
    """``mode``: normal, cortado, trocado, assinatura, 404 ou parado."""

    def __init__(self) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self._keys = [Ed25519PrivateKey.generate() for _ in range(3)]
        self.public = ",".join(
            base64.b64encode(k.public_key().public_bytes_raw()).decode() for k in self._keys[:2]
        )
        self.mode, self.version, self.installer, self.size = "normal", "", Path(), 0
        self.requests: list[str] = []
        self.release = threading.Event()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                server.requests.append(self.path)
                try:
                    server._answer(self)
                except OSError:
                    pass  # o app desistiu ou foi encerrado

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def offer(self, version: str, installer: Path, installed_size: int, mode: str = "normal"):
        self.version, self.installer, self.size, self.mode = (
            version,
            installer,
            installed_size,
            mode,
        )
        self.requests.clear()
        self.release.clear()

    def manifest(self) -> bytes:
        from featherbox.core import update_manifest

        with self.installer.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        package = {
            "url": f"{self.url}/download/v{self.version}/{INSTALLER}",
            "size": self.installer.stat().st_size,
            "sha256": digest,
            "installed_size": self.size,
        }
        data: dict[str, Any] = {
            "format": 1,
            "version": self.version,
            "notes": "Versão de prova.",
            "pub_date": "2026-12-24T12:00:00Z",
            "platforms": {update_manifest.PLATFORM: package},
        }
        key = self._keys[2 if self.mode == "assinatura" else 0]  # a terceira o app não conhece
        signature = key.sign(update_manifest.signed_bytes(data))
        return json.dumps(data | {"signature": base64.b64encode(signature).decode()}).encode()

    def _answer(self, request: BaseHTTPRequestHandler) -> None:
        if self.mode == "404":
            request.send_error(404)
        elif request.path == "/latest.json":
            content = self.manifest()
            request.send_response(200)
            request.send_header("Content-Length", str(len(content)))
            request.end_headers()
            request.wfile.write(content)
        elif request.path == f"/download/v{self.version}/{INSTALLER}":
            self._send_installer(request)
        else:
            request.send_error(404)

    def _send_installer(self, request: BaseHTTPRequestHandler) -> None:
        size = self.installer.stat().st_size
        half, sent = size // 2, 0
        request.send_response(200)
        request.send_header("Content-Length", str(size))
        request.end_headers()
        with self.installer.open("rb") as file:
            while block := file.read(1 << 20):
                if sent >= half and self.mode in ("cortado", "parado"):
                    if self.mode == "parado":
                        self.release.wait(600)
                    request.close_connection = True
                    return
                if self.mode == "trocado" and sent <= half < sent + len(block):
                    block = bytes([block[0] ^ 0xFF]) + block[1:]
                request.wfile.write(block)
                sent += len(block)

    def downloads(self) -> int:
        return sum(path.startswith("/download/") for path in self.requests)

    def close(self) -> None:
        self.release.set()
        self._http.shutdown()
        self._http.server_close()


# -- perfil inventado: roda com o Python e o código de cada versão ---------------------
SECRETS = {
    "deepseek_api_key": "sk-inventada-0000-não-é-chave",
    "google_token": json.dumps({"refresh_token": "1//token-inventado-prova-12", "token": "ya29.x"}),
}
ENV_SECRET = "sk-inventada-1111-do-arquivo-env"
PASSWORD = "recuperação inventada 12"
TRASH = {
    "relatório.txt": "texto inventado, com ação\n".encode(),
    "dados.bin": bytes(range(256)) * 400,
}


def create_profile(services, login: bool) -> None:
    """340 registros nas ferramentas que a 0.1.0 já tinha, mais Lixeira, ajustes e segredos."""
    from featherbox.services.backup import BackupManager

    def data(tool: str):
        return services.tool_context(tool).data

    for i in range(300):
        snippet = {"title": f"Histórico {i:03d}", "content": f"echo {i} ação\n" * 20}
        snippet |= {"kind": "texto", "tags": [str(i)], "description": "inventado"}
        data("snippets").add("snippets", snippet)
    ping = services.service("ping")
    for i in range(20):
        ping.add_target(f"https://servico-{i}.exemplo.test/situação")
    for i in range(20):
        endpoint = {"url": f"https://projeto-{i}.exemplo.test/", "label": "produção"}
        project = {"name": f"Padaria São José {i}", "endpoints": [endpoint]}
        data("painel_status").add("projetos", project)
    services.settings.update(
        theme_mode="light",
        theme_style="material",
        trash_retention_days=45,
        ping_interval_minutes=23,
        sidebar_expanded=False,
    )
    if hasattr(services, "login"):  # versão nova: senha de entrada opcional
        if login:
            services.login.create("senha-de-teste-forte", "AAAAA-BBBBB-CCCCC-DDDDD")
        else:
            services.login.skip()
    else:  # versão antiga: campo login_enabled
        services.settings.update(login_enabled=login)
    services.settings.set_state("exemplo.estado", {"posição": [1, 2, 3]})
    for name, value in SECRETS.items():
        services.settings.set_secret(name, value)
    for name, content in TRASH.items():
        services.trash.create("image_batch", name, content)
    BackupManager(services).set_password(PASSWORD, n=2**14)


def portrait(services) -> dict[str, Any]:
    """Tudo o que há no perfil, decifrado, no mesmo formato para as duas versões."""
    records = {}
    for tool, group, item, payload, created, changed in services.db.execute(
        "SELECT tool_id, collection, item_id, payload, created_at, updated_at FROM tool_data"
    ):
        value = json.loads(services.cipher.decrypt(payload))
        records[f"{tool}/{group}/{item}"] = [value, created, changed]
    settings = {
        key: json.loads(value)
        for key, value in services.db.execute("SELECT key, value FROM config")
        if not key.startswith("secret.")
    }
    trash = {
        item.id: [item.tool_id, item.name, hashlib.sha256(item.path.read_bytes()).hexdigest()]
        for item in services.trash.list_pending()
    }
    secrets = {name: services.settings.get_secret(name) for name in (*SECRETS, "backup_key")}
    env = services.env.deepseek_api_key.get_secret_value()
    return {
        "registros": records,
        "ajustes": settings,
        "lixeira": trash,
        "segredos": secrets,
        "env": env,
    }


def step(root: Path, data: Path, action: str, output: Path) -> None:
    sys.path[0] = str(root)
    import featherbox
    from featherbox.core.context import create_services

    if not Path(featherbox.__file__).resolve().is_relative_to(root.resolve()):
        raise ProofError("O código carregado não é o da versão pedida.")
    services = create_services(data)
    try:
        if action.startswith("criar"):
            create_profile(services, login=action == "criar-com-login")
        result = portrait(services) | {"versao": featherbox.__version__}
    finally:
        services.shutdown()
    output.write_text(json.dumps(result, ensure_ascii=False), "utf-8")


# -- provas --------------------------------------------------------------------------
def version_in(root: Path) -> str:
    try:
        return json.loads((root / "instalado.json").read_text("utf-8"))["version"]
    except (OSError, ValueError):
        return ""


def leaks(folder: Path) -> list[str]:
    """Arquivos com um segredo inventado em claro, em UTF-8, UTF-16 ou base64."""
    texts = [SECRETS["deepseek_api_key"], "1//token-inventado-prova-12", ENV_SECRET, PASSWORD]
    needles = []
    for text in texts:
        raw = text.encode("utf-8")
        needles += [raw, text.encode("utf-16-le"), base64.b64encode(raw).rstrip(b"=")[:-1]]
    found = []
    for path in folder.rglob("*"):
        if path.is_file() and path.name != ".env":
            content = path.read_bytes()
            if any(needle in content for needle in needles):
                found.append(path.relative_to(folder).as_posix())
    return found


class Person:
    """Um usuário inventado: pastas, programa e dados, longe dos de verdade."""

    def __init__(self, proof: Proof, name: str, user: str = "usuario") -> None:
        self.proof, self.home = proof, proof.folder / name / user
        self.data = self.home / "local" / "Featherbox"
        self.root = self.home / "local" / "Programas" / "Featherbox"
        self.diary = self.home / "diario.txt"
        self.exe = _executavel()
        self.env = self.exe.isolated_environment(self.home)
        self.env |= {
            "FEATHERBOX_DATA_DIR": str(self.data),
            "PROVA_RAIZ": str(self.root),
            "PROVA_DIARIO": str(self.diary),
            "PROVA_URL": proof.server.url,
            "PROVA_PUBLICA": proof.server.public,
            "PYTHONUTF8": "1",
            # Nada sai do computador: só o servidor da prova fica fora do proxy, que não existe.
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "127.0.0.1",
        }

    @property
    def program(self) -> Path:
        return self.root / "app" / "Featherbox.exe"

    def profile(self, action: str, clone: Path, python: Path) -> dict[str, Any]:
        output = self.home / "passo.json"
        output.unlink(missing_ok=True)
        command = [python, __file__, "passo", clone, self.data, action, output]
        done = subprocess.run(
            [str(item) for item in command],
            env=self.env,
            cwd=self.home,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if done.returncode:
            raise ProofError(f"O passo {action} falhou: {done.stderr[-1500:]}")
        return json.loads(output.read_text("utf-8"))

    def create(self) -> dict[str, Any]:
        return self.profile("criar", self.proof.base / "a", self.proof.python)

    def read(self) -> dict[str, Any]:
        return self.profile("ler", self.proof.base / "b", self.proof.python)

    def run(self, command: list[str], limit: float = 180) -> int:
        """Um programa que termina sozinho; devolve o código de saída."""
        with self.exe.opened(command, self.env, self.home) as running:
            end = time.monotonic() + limit
            while running.alive():
                if time.monotonic() > end:
                    raise ProofError(f"{Path(command[0]).name} não terminou no prazo.")
                time.sleep(0.05)
            return running.exit_code()

    def install(self, name: str, *options: str) -> int:
        place = f"/D={self.root}".split(" ")  # por último e sem aspas
        return self.run([str(self.proof.setup(name)), *options, "/S", *place])

    def uninstall(self) -> int:
        """Por uma cópia, como o Windows faz, para ter o código de saída."""
        copy = self.home / "temp" / "un.exe"
        shutil.copyfile(self.root / "Desinstalar.exe", copy)
        return self.run([str(copy), "/S", *f"_?={self.root}".split(" ")])

    @contextmanager
    def open(self, program: Path | None = None, **extra: str):
        command = [str(program or self.program)]
        self.exe.refuse_real_data(self.data)
        with self.exe.opened(command, self.env | extra, self.home) as running:
            yield running

    def notes(self) -> list[str]:
        """O diário sem as horas: "9.0.0 estado available 9.0.1"."""
        if not self.diary.exists():
            return []
        return [line.split(" ", 1)[1] for line in self.diary.read_text("utf-8").splitlines()]

    def time_of(self, text: str) -> float:
        for line in self.diary.read_text("utf-8").splitlines():
            if line.split(" ", 1)[1] == text:
                return float(line.split(" ", 1)[0])
        raise ProofError(f"O diário não tem {text!r}.")

    def wait(self, condition: Callable[[], Any], limit: float, what: str) -> Any:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if result := condition():
                return result
            time.sleep(0.05)
        raise ProofError(f"Não aconteceu em {limit:.0f} s: {what}. Diário: {self.notes()[-6:]}")

    def errors(self) -> list[str]:
        return self.exe._log_errors(self.data, {})


class Proof:
    def __init__(self, base: Path, name: str) -> None:
        self.base = base
        self.python = base / "venv" / "Scripts" / "python.exe"
        self.packages = json.loads((base / "pacotes.json").read_text("utf-8"))
        self.folder = base / "provas" / f"{name}-{time.strftime('%H%M%S')}"
        self.folder.mkdir(parents=True)
        self.server = Server()
        self.failures: list[str] = []
        self.measures: dict[str, Any] = {}

    def setup(self, name: str) -> Path:
        return self.base / f"setup-{name}" / INSTALLER

    def offer(self, name: str, mode: str = "normal") -> None:
        package = self.packages[name]
        self.server.offer(package["version"], self.setup(name), package["installed_size"], mode)

    def ok(self, condition: Any, text: str) -> None:
        print(f"[{'ok' if condition else 'FALHOU'}] {text}", flush=True)
        if not condition:
            self.failures.append(text)

    def same(self, before: dict[str, Any], after: dict[str, Any], text: str) -> None:
        """O que havia continua igual; o app pode anotar ajustes novos dele."""
        wrong = [
            f"{part}:{key}"
            for part in ("registros", "ajustes", "lixeira", "segredos")
            for key, value in before[part].items()
            if after[part].get(key) != value
        ]
        if len(before["registros"]) != len(after["registros"]):
            wrong.append("quantidade de registros")
        count = f"{len(before['registros'])} registros, {len(before['lixeira'])} na Lixeira"
        self.ok(not wrong, f"{text}: dados iguais ({count}) {wrong[:3] or ''}")

    def finish(self, what: str) -> int:
        self.server.close()
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
        except FileNotFoundError:
            pass
        result = {"commit": self.packages["commit"], "falhas": self.failures, **self.measures}
        path = self.base / "provas" / f"{what}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
        print(f"{what}: {len(self.failures)} falha(s). {path}")
        if not self.failures:
            shutil.rmtree(self.folder, ignore_errors=True)
        return 1 if self.failures else 0


def _updated(p: Proof, person: Person, running, limit: float = 240) -> None:
    """Espera a 9.0.1 abrir sozinha, mede e confere o fim da troca."""
    lowest = [shutil.disk_usage(p.base).free]

    def reopened() -> bool:
        lowest[0] = min(lowest[0], shutil.disk_usage(p.base).free)
        return "9.0.1 inicio" in person.notes()

    first = lowest[0]
    person.wait(reopened, limit, "a versão nova abrir")
    seconds = person.time_of("9.0.1 inicio") - person.time_of("9.0.0 instalador")
    p.measures.setdefault("segundos_entre_fechar_e_reabrir", round(seconds, 1))
    p.measures.setdefault("pico_de_disco_mb", (first - lowest[0]) >> 20)
    person.wait(lambda: not (person.root / "anterior").exists(), 90, "apagar a versão anterior")
    mains = [n for n in person.notes() if n.endswith(" inicio")]
    p.ok(mains == ["9.0.0 inicio", "9.0.1 inicio"], "um só app de cada versão foi aberto")
    p.ok(not running.alive() and version_in(person.root) == "9.0.1", "a 9.0.1 está instalada")


def case_update(p: Proof, name: str = "atualiza", user: str = "usuario") -> None:
    person = Person(p, name, user)
    before = person.create()
    p.ok(person.install("a") == 0 and version_in(person.root) == "9.0.0", "9.0.0 instalada")
    p.offer("b")
    with person.open() as running:
        _updated(p, person, running)
    p.same(before, person.read(), "depois da atualização")
    copies = list((person.data / "copias").glob("antes-da-9.0.1-*"))
    p.ok(len(copies) == 1, "cópia dos dados feita antes da versão nova")
    p.ok(not leaks(person.data), f"nenhum segredo em claro no perfil {leaks(person.data)[:3]}")
    p.ok(not person.errors(), f"nenhum erro no registro {person.errors()[:2]}")


def case_names(p: Proof) -> None:
    case_update(p, "nomes com espaço", "José da Silva Ação")


def case_bad_server(p: Proof) -> None:
    person = Person(p, "servidor")
    before = person.create()
    p.ok(person.install("a") == 0, "9.0.0 instalada")
    for mode, last in (
        ("cortado", "failed"),
        ("trocado", "failed"),
        ("assinatura", "check_error"),
        ("404", "check_error"),
    ):
        person.diary.unlink(missing_ok=True)
        p.offer("b", mode)
        with person.open() as running:
            person.wait(
                lambda last=last: any(f"estado {last}" in n for n in person.notes()), 120, mode
            )
            time.sleep(2)
            left = [f for f in (person.root / "atualizacao").rglob("*") if f.is_file()]
            p.ok(running.alive() and not left, f"{mode}: a 9.0.0 continua aberta e sem sobras")
        p.ok("9.0.0 instalador" not in person.notes(), f"{mode}: o instalador não foi aberto")
    p.ok(version_in(person.root) == "9.0.0", "a 9.0.0 continua instalada")
    p.same(before, person.read(), "depois dos servidores ruins")


def case_crashes(p: Proof) -> None:
    def downloading(person: Person) -> bool:
        parts = (person.root / "atualizacao").rglob("*.part")
        return any(part.stat().st_size > 1 << 20 for part in parts)

    def extracting(person: Person) -> bool:
        return (person.root / "nova" / "_internal").exists()

    def swapped(person: Person) -> bool:
        return version_in(person.root) == "9.0.1"

    for moment, reached, mode in (
        ("no download", downloading, "parado"),
        ("na extração", extracting, "normal"),
        ("logo depois da troca", swapped, "normal"),
    ):
        person = Person(p, f"queda {moment}")
        before = person.create()
        person.install("a")
        p.offer("b", mode)
        with person.open():
            person.wait(lambda person=person, reached=reached: reached(person), 240, moment)
        # O grupo inteiro foi encerrado: o app e o instalador.
        p.server.release.set()
        p.offer("b", "404")
        person.diary.unlink()
        with person.open() as running:
            person.wait(lambda person=person: person.notes(), 60, "abrir depois da queda")
            time.sleep(12)
            p.ok(running.alive(), f"queda {moment}: o app abre de novo ({person.notes()[0]})")
        p.same(before, person.read(), f"queda {moment}")
        p.offer("b")
        if version_in(person.root) == "9.0.0":
            person.diary.unlink()
            with person.open() as running:
                _updated(p, person, running)
            p.same(before, person.read(), f"queda {moment}, atualizado depois")


def case_busy(p: Proof) -> None:
    person = Person(p, "ocupado")
    before = person.create()
    person.install("a")
    p.offer("b")
    with person.open(PROVA_OCUPADO="75") as running:
        person.wait(
            lambda: any("estado waiting" in n for n in person.notes()), 60, "esperar a tarefa"
        )
        with person.open() as second:  # a segunda só chama a primeira
            person.wait(lambda: not second.alive(), 30, "a segunda instância sair")
            p.ok(second.exit_code() == 0, "a segunda instância sai sem erro")
        p.ok("9.0.0 instalador" not in person.notes(), "com tarefa em andamento, não instala")
        person.wait(lambda: "9.0.1 inicio" in person.notes(), 240, "a versão nova abrir")
        waited = person.time_of("9.0.0 instalador") - person.time_of("9.0.0 inicio")
        p.ok(waited >= 74, f"só instalou depois da tarefa ({waited:.0f} s)")
        time.sleep(8)
        p.ok(not running.alive() and p.server.downloads() == 1, "um download só")
    p.same(before, person.read(), "depois de esperar")


def case_refused(p: Proof) -> None:
    person = Person(p, "ruim")
    before = person.create()
    person.install("a")
    p.offer("ruim")
    with person.open():
        person.wait(
            lambda: person.notes().count("9.0.0 inicio") == 2, 240, "a versão de antes reabrir"
        )
        p.offer("ruim", "404")
        time.sleep(15)
    p.ok(version_in(person.root) == "9.0.0", "a versão que não abre foi recusada")
    p.ok(not (person.root / "nova").exists(), "sem sobras da versão recusada")
    p.same(before, person.read(), "depois da recusa")


def case_older(p: Proof) -> None:
    person = Person(p, "mais antiga")
    before = person.create()
    person.install("b")
    p.offer("a")
    with person.open():
        person.wait(lambda: "9.0.1 estado none" in person.notes(), 60, "procurar")
        time.sleep(3)
    p.ok(p.server.downloads() == 0, "a versão mais antiga não é baixada")
    p.ok(person.install("a", "/PASSIVO") == 5, "o instalador mais antigo sai com o código 5")
    p.ok(version_in(person.root) == "9.0.1", "a 9.0.1 continua instalada")
    p.same(before, person.read(), "depois da versão antiga")


def case_uninstall(p: Proof) -> None:
    from scripts.copia_dados import hashes

    person = Person(p, "desinstala")
    person.create()
    person.install("a")
    p.offer("b", "404")
    with person.open():
        person.wait(lambda: any("check_error" in n for n in person.notes()), 60, "abrir")
    before = hashes(person.data)
    p.ok(person.uninstall() == 0 and not person.root.exists(), "o programa saiu inteiro")
    p.ok(hashes(person.data) == before, f"os dados ficaram iguais ({len(before)} arquivos)")


def case_portable(p: Proof) -> None:
    person = Person(p, "portatil")
    person.create()
    p.offer("b")
    with person.open(p.base / "a" / "dist" / "Featherbox" / "Featherbox.exe") as running:
        time.sleep(60)
        p.ok(running.alive(), "a cópia portátil abre")
    p.ok(not p.server.requests, "a cópia portátil não procura nada em 60 s")


CASES = {
    "atualiza": case_update,
    "nomes": case_names,
    "servidor": case_bad_server,
    "quedas": case_crashes,
    "ocupado": case_busy,
    "ruim": case_refused,
    "antiga": case_older,
    "desinstala": case_uninstall,
    "portatil": case_portable,
}


# -- a partir do 92efbb8 ---------------------------------------------------------------
def from_old(p: Proof, old: Path) -> None:
    """O caminho de quem usa a pasta antiga: guardar, instalar, abrir, voltar."""
    from scripts import copia_dados

    program = old / "dist" / "Featherbox"
    if git(old, "rev-parse", "HEAD")[:7] != "92efbb8" or not old.is_relative_to(p.base.parent):
        raise ProofError("A versão antiga precisa ser um clone do 92efbb8, ao lado da base.")
    python = old / ".venv" / "Scripts" / "python.exe"
    person = Person(p, "dono", "José da Silva")
    folder = person.home / "antigo com espaço"  # cópia: um .env inventado fica ao lado dela
    shutil.copytree(program, folder)
    before = person.profile("criar-com-login", old, python)
    p.ok(len(before["registros"]) == 340, "perfil criado pelo código do 92efbb8")
    exe = _executavel()
    first = exe.open_profile(folder / "Featherbox.exe", person.data, person.home / "aberto")
    p.ok(first["aprovado"], f"o executável antigo abre o perfil {first['problemas'][:2]}")
    before = person.profile("ler", old, python)
    (folder / ".env").write_text(f"DEEPSEEK_API_KEY={ENV_SECRET}\n", "utf-8")
    program_before = copia_dados.hashes(folder)

    # O atalho da Área de Trabalho, no lugar onde a compilação de TESTE cria o dela.
    link = person.root / "atalhos" / "area" / "Featherbox.lnk"
    link.parent.mkdir(parents=True)
    copia_dados._powershell(
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK);"
        "$s.TargetPath=$env:ALVO;$s.Save()",
        LINK=str(link),
        ALVO=str(folder / "Featherbox.exe"),
    )
    copy = person.home / "copia antes"
    copia_dados.keep(person.data, folder, copy, link, only_these=True)
    p.ok((person.data / ".env").is_file(), "o .env do antigo foi para a pasta de dados")

    p.ok(person.install("b") == 0, "9.0.1 instalada por cima da situação antiga")
    kept = copy / copia_dados.OLD_LINK
    p.ok(copia_dados.link_target(link) == person.program, "o atalho passa a abrir o app novo")
    p.ok(copia_dados.link_target(kept) == folder / "Featherbox.exe", "o guardado abre o antigo")
    p.offer("b", "404")
    with person.open() as running:
        person.wait(lambda: person.notes(), 60, "o app novo abrir")
        time.sleep(20)
        p.ok(running.alive(), "o app novo abre os dados do antigo")
    after = person.read()
    p.same(before, after, "do 92efbb8 para o novo, com os segredos migrados")
    p.ok(after["env"] == ENV_SECRET, "a chave que só estava no .env antigo continua valendo")
    p.ok((person.data / "chaves.sqlite3").is_file(), "chaves.sqlite3 criado")
    p.ok(any((person.data / "copias").glob("antes-da-*")), "o app fez a cópia dele")
    p.ok(not leaks(person.data), f"nenhum segredo em claro {leaks(person.data)[:3]}")
    p.ok(not person.errors(), f"nenhum erro no registro {person.errors()[:2]}")
    p.ok(copia_dados.hashes(folder) == program_before, "a pasta antiga continua igual")

    # Voltar só o programa: os dados de agora, abertos pelo antigo.
    back = person.profile("ler", old, python)
    lost = [name for name, value in before["segredos"].items() if back["segredos"][name] != value]
    p.measures["perdido_ao_voltar_so_o_programa"] = lost
    p.same(before | {"segredos": {}}, back, "o antigo abre os dados usados pelo novo")

    # Voltar também os dados.
    running = copia_dados.running
    copia_dados.running = lambda _folders=None: running([folder, person.root])
    try:
        copia_dados.restore(person.data, copy)
    finally:
        copia_dados.running = running
    p.same(before, person.profile("ler", old, python), "volta completa pela cópia")
    (folder / ".env").rename(folder / "env-guardado.txt")  # opened não abre programa com .env
    last = exe.open_profile(folder / "Featherbox.exe", person.data, person.home / "aberto")
    p.ok(last["aprovado"], f"o executável antigo abre os dados devolvidos {last['problemas'][:2]}")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["passo"]:
        root, data, action, output = argv[1:]
        step(Path(root), Path(data), action, Path(output))
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("comando", choices=["preparar", "casos", "antiga"])
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--nsis", type=Path, default=ROOT / "build" / "nsis")
    parser.add_argument("--antigo", type=Path)
    parser.add_argument("--so", nargs="+", choices=CASES, default=list(CASES))
    args = parser.parse_args(argv)
    try:
        base = check_base(args.base)
        if args.comando == "preparar":
            prepare(base, args.commit, args.nsis.resolve())
            return 0
        proof = Proof(base, args.comando)
        steps = {name: CASES[name] for name in args.so}
        if args.comando == "antiga":
            if not args.antigo:
                raise ProofError("Informe --antigo.")
            steps = {"antiga": lambda p: from_old(p, args.antigo.resolve())}
        for name, action in steps.items():
            print(f"== {name}", flush=True)
            try:
                action(proof)
            except (ProofError, OSError, _executavel().RunError) as error:
                proof.ok(False, f"{name}: {error}")
        return proof.finish(args.comando)
    except ProofError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
