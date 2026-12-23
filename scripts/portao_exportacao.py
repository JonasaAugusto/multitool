"""Prova que as ferramentas funcionam fora do Featherbox, em ambiente limpo.

    python scripts/portao_exportacao.py                 # todas as convertidas
    python scripts/portao_exportacao.py qr_code --tela  # só estas, mesmo que pendentes

Cada ferramenta é exportada para uma pasta temporária e instalada em um ambiente virtual novo, só
com os requisitos exportados. Ali rodam os testes, a ajuda da linha de comando e o exemplo do
README. Com --tela, instala também o PySide6 e abre a página sem mostrar janela.

scripts/ferramentas_pendentes.txt lista as que ainda não foram convertidas.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from featherbox import export  # noqa: E402

TIMEOUT = 120  # segundos por processo
CLOSED_PROXY = "http://127.0.0.1:9"
_REMOVED = re.compile(
    r"^(PYTHON.*|FEATHERBOX_.*|DEEPSEEK_.*|VIRTUAL_ENV.*|QT_.*|.*(KEY|TOKEN|SECRET|PASSWORD).*)$"
)
_INSTALLER = ("UV_", "PIP_")  # índice privado ou cache configurado na máquina

ISOLATION = """\
import importlib.util, sys
found = [name for name in sys.argv[1:] if importlib.util.find_spec(name)]
sys.exit("ambiente contaminado: " + ", ".join(found) if found else 0)
"""
SCREEN = """\
import importlib, sys, tomllib
from pathlib import Path

from PySide6.QtWidgets import QApplication

from featherbox_kit.qt.host import StandaloneContext

tool_id = sys.argv[1]
entry = tomllib.loads(Path(tool_id, "tool.toml").read_text("utf-8-sig"))["entry"]
module, _, page_class = entry.partition(":")
app = QApplication([])
context = StandaloneContext(tool_id)
page = getattr(importlib.import_module(f"{tool_id}.{module}"), page_class)(context)
page.show()
app.processEvents()
if hasattr(page, "shutdown"):
    page.shutdown()
page.close()
context.close()
app.processEvents()
"""


class GateError(Exception):
    """Uma etapa falhou. A mensagem traz a saída do processo."""


def pending(root: Path = ROOT) -> list[str]:
    text = (root / "scripts" / "ferramentas_pendentes.txt").read_text("utf-8-sig")
    lines = (line.partition("#")[0].strip() for line in text.splitlines())
    return [line for line in lines if line]


def list_problems(root: Path = ROOT) -> list[str]:
    """Erros da lista de pendentes e do formato das ferramentas que não estão nela."""
    listed, tools = pending(root), export.discover(root)
    problems = [
        f"ferramentas_pendentes.txt: {tool_id} não existe em featherbox/tools"
        for tool_id in listed
        if tool_id not in tools
    ]
    problems += [
        f"ferramentas_pendentes.txt: {tool_id} aparece mais de uma vez"
        for tool_id in sorted({item for item in listed if listed.count(item) > 1})
    ]
    for tool_id, folder in tools.items():
        if tool_id not in listed:
            problems += export.check(folder, root / export.KIT)
    return problems


def clean_environment() -> dict[str, str]:
    """Sem chaves, sem caminhos do Python e sem o ambiente virtual de quem chamou."""
    return {
        name: value
        for name, value in os.environ.items()
        if name.upper().startswith(_INSTALLER) or not _REMOVED.match(name.upper())
    }


def _kill_tree(process: subprocess.Popen) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.kill()
    process.wait()


def run(step: str, args: list[object], cwd: Path, env: dict[str, str]) -> None:
    """Executa uma etapa; a saída só aparece se ela falhar."""
    started = time.monotonic()
    # Arquivo em vez de pipe: um processo neto que sobreviva não prende a leitura.
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            [str(arg) for arg in args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=sys.platform != "win32",
        )
        try:
            code = process.wait(TIMEOUT)
            reason = f"código {code}"
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            code, reason = 1, f"passou de {TIMEOUT} s"
        except BaseException:
            _kill_tree(process)
            raise
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace").strip()
    if code:
        raise GateError(f"{step}: {reason}\n{text}")
    print(f"  ok     {step} ({time.monotonic() - started:.1f} s)", flush=True)


def _verify(tool_id: str, root: Path, work: Path, screen: bool) -> None:
    project, venv = work / "projeto", work / "ambiente"
    env = clean_environment()
    exported = export.export_tool(tool_id, project, root)
    print(f"  ok     exportar ({len(exported.files)} arquivos)", flush=True)

    uv = shutil.which("uv")
    create = [uv, "venv", "--python", sys.executable] if uv else [sys.executable, "-m", "venv"]
    run("criar ambiente", [*create, venv], work, env)
    python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    def install(step: str, file: str) -> None:
        pip = (
            [uv, "pip", "install", "--python", python]
            if uv
            else [python, "-m", "pip", "install", "--no-input", "--disable-pip-version-check"]
        )
        run(step, [*pip, "-r", file], project, env)

    install("instalar requisitos", "requirements-testes.txt")
    # Mesmo com --tela, a lógica é provada antes de o PySide6 entrar no ambiente.
    run(
        "sem Featherbox e sem PySide6",
        [python, "-c", ISOLATION, "featherbox", "PySide6"],
        project,
        env,
    )
    run("testes", [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", tool_id], project, env)
    run("cli --help", [python, "-m", f"{tool_id}.cli", "--help"], project, env)

    text = (project / tool_id / "README.md").read_text("utf-8-sig")
    example = project / "exemplo_do_readme.py"
    example.write_text(export.readme_section(text)[1] or "", "utf-8")
    offline = {name: value for name, value in env.items() if name.upper() != "NO_PROXY"}
    offline |= dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), CLOSED_PROXY)
    run("exemplo do README, sem rede", [python, example.name], project, offline)

    if screen and (project / tool_id / "ui.py").is_file():
        install("instalar a tela", "requirements-tela.txt")
        run("tela sem Featherbox", [python, "-c", ISOLATION, "featherbox"], project, env)
        offscreen = {**env, "QT_QPA_PLATFORM": "offscreen"}
        run("abrir e fechar a tela", [python, "-c", SCREEN, tool_id], project, offscreen)
    elif screen:
        print("  -      a ferramenta não tem tela", flush=True)


def verify(tool_id: str, root: Path = ROOT, *, screen: bool = False, keep: bool = False) -> bool:
    print(f"{tool_id}", flush=True)
    started = time.monotonic()
    work = Path(tempfile.mkdtemp(prefix=f"featherbox-portao-{os.getpid()}-")).resolve()
    try:
        if work.is_relative_to(root.resolve()):
            raise GateError("a pasta temporária fica dentro do repositório; ajuste TEMP")
        _verify(tool_id, root, work, screen)
    except (GateError, export.ExportError, OSError) as error:
        print(f"  FALHA  {error}", flush=True)
        return False
    finally:
        if keep:
            print(f"  mantido em {work}", flush=True)
        else:
            shutil.rmtree(work, ignore_errors=True)
            if work.exists():
                print(f"  aviso: não consegui apagar {work}", flush=True)
    print(f"  aprovada em {time.monotonic() - started:.1f} s", flush=True)
    return True


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("ids", nargs="*", help="ferramentas; sem nenhuma, todas as convertidas")
    parser.add_argument("--tela", action="store_true", help="instala o PySide6 e abre a tela")
    parser.add_argument("--manter", action="store_true", help="não apaga as pastas temporárias")
    args = parser.parse_args(argv)

    failed = []
    ids = list(dict.fromkeys(args.ids))
    if not ids:
        listed = pending(root)
        ids = [tool_id for tool_id in export.discover(root) if tool_id not in listed]
        wrong = [p for p in list_problems(root) if p.startswith("ferramentas_pendentes.txt")]
        for problem in wrong:
            print(problem)
        failed += wrong
        print(f"{len(ids)} convertida(s), {len(listed)} pendente(s).")
    failed += [i for i in ids if not verify(i, root, screen=args.tela, keep=args.manter)]
    if failed:
        print("Portão reprovado.")
        return 1
    print("Portão aprovado." if ids else "Nada a verificar: nenhuma ferramenta convertida.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
