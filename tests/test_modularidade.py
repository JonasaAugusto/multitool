"""Parte rápida do portão de exportação: sem rede e sem ambiente virtual.

A prova completa é ``python scripts/portao_exportacao.py``.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from importlib.metadata import packages_distributions
from types import SimpleNamespace

import pytest

from featherbox import export
from featherbox.core.registry import ToolRegistry
from featherbox.selftest import HEAVY_MODULES


def _load_gate():
    file = export.ROOT / "scripts" / "portao_exportacao.py"
    spec = importlib.util.spec_from_file_location("portao_exportacao", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate()


@pytest.fixture
def repo(fake_repo):
    """Repositório fictício com a lista de pendentes vazia."""
    fake_repo.write(fake_repo.root, {"scripts/ferramentas_pendentes.txt": "# nenhuma\n"})
    return fake_repo


def test_every_tool_is_pending_or_exportable():
    assert gate.list_problems() == []


def test_gate_sees_the_same_tools_as_the_app():
    assert set(export.discover()) == set(ToolRegistry().manifests)


def test_app_opens_without_heavy_modules(tmp_path):
    code = """
import sys
import featherbox.app
from featherbox.core.registry import ToolRegistry
from featherbox.selftest import HEAVY_MODULES
assert ToolRegistry().manifests
kit = (
    "ai chunks cli cli_ai data deepseek download net ocr processes programs prompts sensitive "
    "textdiff transcription passwords media inference outgoing ai_cost quotes h264 gpu cli_gpu "
    "qt.ai_panel qt.edits_view qt.clipboard qt.host qt.password_field qt.hardware_option "
    "qt.model_card qt.gpu_card"
)
heavy = (*HEAVY_MODULES, *(f"featherbox_kit.{name}" for name in kit.split()))
loaded = [name for name in heavy if name in sys.modules]
assert not loaded, loaded
"""
    env = {**os.environ, "FEATHERBOX_DATA_DIR": str(tmp_path), "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=export.ROOT, env=env, capture_output=True, timeout=60
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


# Pacote de ferramenta que o núcleo já carrega ao abrir: não há o que adiar.
LOADED_BY_THE_CORE = {"cryptography"}  # login, segredos e backup


def _tool_packages() -> dict[str, set[str]]:
    """Pacote → ferramentas que o pedem, inclusive as pastas que ainda não aparecem no app."""
    found: dict[str, set[str]] = {}
    for file in (export.ROOT / "featherbox" / "tools").glob("*/requirements.txt"):
        for line in file.read_text("utf-8").splitlines():
            if name := re.match(r"\s*([A-Za-z0-9][\w.-]*)", line):
                found.setdefault(export.normalize(name[1]), set()).add(file.parent.name)
    return found


def _outside_the_list(heavy) -> set[str]:
    modules: dict[str, set[str]] = {}
    for module, packages in packages_distributions().items():
        for package in packages:
            modules.setdefault(export.normalize(package), set()).add(module)
    # Basta o módulo principal: os auxiliares ("_yaml", "pypdfium2_raw") só entram com ele.
    packages = _tool_packages().keys() - LOADED_BY_THE_CORE
    return {name for name in packages if not modules.get(name, set()) & set(heavy)}


def test_every_tool_package_is_watched_at_startup():
    assert not _outside_the_list(HEAVY_MODULES), "falta em HEAVY_MODULES, no selftest.py"


def test_a_package_taken_off_the_list_is_noticed():
    for module, package in (("yt_dlp_ejs", "yt-dlp-ejs"), ("PIL", "pillow"), ("jwt", "pyjwt")):
        assert _outside_the_list(set(HEAVY_MODULES) - {module}) == {package}


def test_unfinished_tools_stay_out_of_the_app():
    """Sem modelo escolhido, as duas não têm tool.toml. Tire daqui a que ficar pronta."""
    assert not {"texto_voz", "separar_voz"} & set(ToolRegistry().manifests)


# Nome no kit → onde pode ser definido. O segundo run_process só traduz os erros do primeiro.
SINGLE_IMPLEMENTATION = {
    "find_program": {"featherbox_kit/programs.py"},
    "run_program": {"featherbox_kit/programs.py"},
    "run_process": {"featherbox_kit/processes.py", "featherbox_kit/transcription/runner.py"},
    "is_public": {"featherbox_kit/net.py"},
    "same_file": {"featherbox_kit/files.py"},
}
# Cada forma de abrir um programa ou de decidir se um endereço é público, e quem pode usá-la.
RUNS_PROGRAMS = {"featherbox_kit/programs.py", "featherbox/tools/snippets/runner.py"}
ONLY_IN = {
    "subprocess": RUNS_PROGRAMS,
    "create_subprocess_exec": set(),
    "create_subprocess_shell": set(),
    "QProcess": set(),
    "Popen": RUNS_PROGRAMS,
    "os.system": set(),
    "startfile": set(),
    "get_context": {"featherbox_kit/processes.py"},
    "is_global": {"featherbox_kit/net.py"},
    "is_private": set(),
    "getaddrinfo": {"featherbox_kit/net.py"},
}


def test_programs_processes_and_network_have_a_single_implementation():
    """MOD-15: a ferramenta usa o kit, em vez de ter a própria cópia."""
    defined = {name: set() for name in SINGLE_IMPLEMENTATION}
    used = {name: set() for name in ONLY_IN}
    for folder in (export.ROOT / "featherbox" / "tools", export.ROOT / export.KIT):
        for file in folder.rglob("*.py"):
            if "tests" in file.parts:
                continue
            place = file.relative_to(export.ROOT).as_posix()
            for node in ast.walk(ast.parse(file.read_text("utf-8"))):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    # "_same_file" também é cópia
                    defined.get(node.name.lstrip("_"), set()).add(place)
                for name in _used_names(node):
                    used.get(name, set()).add(place)
    assert defined == SINGLE_IMPLEMENTATION
    extra = {name: used[name] - allowed for name, allowed in ONLY_IN.items()}
    assert not {name: places for name, places in extra.items() if places}


def _used_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [node.module or "", *(alias.name for alias in node.names)]
    if isinstance(node, ast.Attribute):
        return [node.attr, ast.unparse(node)]  # "system" sozinho é nome comum; "os.system", não
    return []


def test_logic_requirements_never_bring_pyside():
    waiting = gate.pending()
    for tool_id, folder in export.discover().items():
        if tool_id not in waiting:
            result = export.closure(folder, export.ROOT / export.KIT)
            names = [r.name for r in (*result.logic.requirements, *result.tests.requirements)]
            assert not [n for n in names if n.startswith(("pyside6", "shiboken6"))], tool_id


def test_kit_modules_can_all_be_exported(repo):
    """Import do app ou pacote fora da tabela no kit aparece aqui, antes de travar alguém."""
    kit = export.ROOT / export.KIT
    names = [
        ".".join((export.KIT, *file.relative_to(kit).with_suffix("").parts))
        for file in kit.rglob("*.py")
        if file.name != "__init__.py"
    ]
    screen = [n for n in names if n.startswith(f"{export.KIT_QT}.")]
    logic = [n for n in names if n not in screen]
    repo.write(
        repo.tool,
        {
            "logic.py": "".join(f"import {n}\n" for n in logic) + "shout = str.upper\n",
            "ui.py": "".join(f"import {n}\n" for n in screen),
        },
    )
    assert export.check(repo.tool, kit) == []


def test_converted_tool_passes(repo):
    assert gate.list_problems(repo.root) == []


def test_new_tool_out_of_format_fails(repo):
    repo.write(repo.root / "featherbox/tools/nova", {"tool.toml": 'id = "nova"\n'})
    found = gate.list_problems(repo.root)
    assert "nova/logic.py: arquivo obrigatório ausente" in found
    repo.write(repo.root, {"scripts/ferramentas_pendentes.txt": "nova  # em conversão\n"})
    assert gate.list_problems(repo.root) == []


def test_pending_id_without_folder_fails(repo, capsys):
    repo.write(repo.root, {"scripts/ferramentas_pendentes.txt": "demo\nsumiu\n"})
    message = "ferramentas_pendentes.txt: sumiu não existe em featherbox/tools"
    assert gate.list_problems(repo.root) == [message]
    assert gate.main([], repo.root) == 1
    assert message in capsys.readouterr().out


def test_pyside_added_to_the_logic_of_a_converted_tool_fails(repo, capsys):
    logic = repo.tool / "logic.py"
    logic.write_text("import PySide6\n" + logic.read_text("utf-8"), "utf-8")
    assert gate.list_problems(repo.root) == [
        "demo/logic.py:1: importa PySide6; só a tela (ui.py) pode"
    ]
    assert gate.main([], repo.root) == 1
    assert "demo/logic.py:1: importa PySide6" in capsys.readouterr().out


def test_gate_discovers_converted_tools_and_accepts_pending_ones_by_name(repo, monkeypatch):
    checked = []
    monkeypatch.setattr(gate, "verify", lambda tool_id, *_a, **_k: checked.append(tool_id) or True)
    assert gate.main([], repo.root) == 0
    repo.write(repo.root, {"scripts/ferramentas_pendentes.txt": "demo\n"})
    assert gate.main([], repo.root) == 0
    assert checked == ["demo"]
    assert gate.main(["demo"], repo.root) == 0
    assert checked == ["demo", "demo"]


def test_environment_of_the_gate_has_no_secrets(monkeypatch):
    removed = ("PYTHONPATH", "VIRTUAL_ENV", "FEATHERBOX_X", "DEEPSEEK_API_KEY", "OUTRA_API_KEY")
    for name in removed:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("UV_CACHE_DIR", "x")
    env = {name.upper() for name in gate.clean_environment()}
    assert not env & set(removed)
    assert {"PATH", "UV_CACHE_DIR"} <= env


def test_step_failure_and_timeout_stop_the_gate(tmp_path, monkeypatch):
    env = gate.clean_environment()
    with pytest.raises(gate.GateError, match="código 3\nmotivo"):
        gate.run("etapa", [sys.executable, "-c", "print('motivo'); exit(3)"], tmp_path, env)
    monkeypatch.setattr(gate, "TIMEOUT", 0.5)
    with pytest.raises(gate.GateError, match="passou de"):
        gate.run("etapa", [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, env)


def test_temporary_folders_are_removed_unless_asked(repo, tmp_path, monkeypatch):
    work = tmp_path / "trabalho"

    def mkdtemp(prefix):
        work.mkdir()
        return str(work)

    monkeypatch.setattr(gate, "tempfile", SimpleNamespace(mkdtemp=mkdtemp))
    monkeypatch.setattr(gate, "_verify", lambda *_a: None)
    assert gate.verify("demo", repo.root)
    assert not work.exists()
    assert gate.verify("demo", repo.root, keep=True)
    assert work.exists()
