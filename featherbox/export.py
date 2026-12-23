"""Leva uma ferramenta para outro projeto: confere o formato, segue os imports e copia.

    python -m featherbox exportar <ferramenta> <destino>

Usa só a biblioteca padrão e nunca executa o código exportado: as dependências saem da leitura
dos imports. O comando precisa do repositório; no executável não há código-fonte para copiar.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import importlib.util
import os
import re
import secrets
import shutil
import sys
import time
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType

from featherbox.core.manifest import ManifestError, load_manifest

ROOT = Path(__file__).resolve().parents[1]
KIT = "featherbox_kit"
KIT_QT = f"{KIT}.qt"
SCREEN_HOST = f"{KIT_QT}.host"  # contexto e janela da tela fora do app
QT_PACKAGES = frozenset(("PySide6", "shiboken6", "qasync", "qt_material", "pytestqt"))
TEST_PACKAGES = frozenset(("pytest", "_pytest"))
REQUIRED_FILES = (
    "__init__.py",
    "tool.toml",
    "logic.py",
    "cli.py",
    "requirements.txt",
    "README.md",
    "tests/__init__.py",
    "tests/test_logic.py",
    "tests/test_cli.py",
)
APP_TEST = "tests/test_ui.py"  # usa as fixtures do app; fica no Featherbox
EXAMPLE_HEADING = "## Usar em outro projeto"
MODELS_FUNCTION = "default_models_dir"  # em logic.py: pasta dos modelos fora do app

# Só entra na cópia o que tem extensão conhecida; o resto é informado, nunca copiado calado.
_SUFFIXES = frozenset(
    ".py .pyi .toml .txt .md .svg .png .jpg .ico .css .qss .html .js .ttf .otf".split()
)
_TEST_DATA_SUFFIXES = frozenset((".json", ".csv"))  # fora de tests/ podem ser dados do usuário
_SKIPPED_FOLDERS = frozenset(
    "__pycache__ build dist logs models node_modules outputs staging tmp trash venv".split()
)
_SECRET_NAME = re.compile(r"(?i)^(credentials|client_secret|token|secrets?|senhas?)(?![a-z])")
_REQUIREMENT = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*==\s*([A-Za-z0-9.!+_-]+)\s*(;.+)?$"
)


class ExportError(Exception):
    """Pedido recusado. A mensagem é para o usuário e nada foi alterado."""


# --- Análise dos imports -------------------------------------------------------------------------


@dataclass(frozen=True)
class Requirement:
    name: str
    version: str
    text: str


@dataclass(frozen=True)
class Group:
    """Arquivos da ferramenta e do kit e requisitos usados por uma parte da ferramenta."""

    files: tuple[Path, ...] = ()
    requirements: tuple[Requirement, ...] = ()


@dataclass(frozen=True)
class Closure:
    """``screen`` e ``tests`` trazem só o que não está em ``logic``."""

    logic: Group
    screen: Group
    tests: Group
    problems: list[str]


@dataclass(frozen=True)
class _Ref:
    line: int
    module: str
    names: tuple[str, ...] = ()
    relative: bool = False


@dataclass
class _Module:
    name: str
    label: str  # caminho mostrado nas mensagens
    file: Path | None = None
    refs: list[_Ref] = field(default_factory=list)
    bound: set[str] | None = None  # nomes definidos no arquivo; None quando não dá para saber


@dataclass(frozen=True)
class _External:
    module: _Module
    line: int
    package: str


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _is_regular(path: Path) -> bool:
    return not _is_link(path) and path.is_file()


def _exists_exactly(path: Path) -> bool:
    """O Windows ignora maiúsculas no disco, mas o import do Python não."""
    return _is_regular(path) and path.name in os.listdir(path.parent)


def _source_files(tool_dir: Path) -> tuple[list[Path], list[Path]]:
    """(arquivos que podem ser copiados, itens deixados de fora)."""
    files: list[Path] = []
    ignored: list[Path] = []

    def visit(folder: Path) -> None:
        for item in sorted(folder.iterdir()):
            if item.name == "__pycache__":
                continue
            in_tests = "tests" in item.relative_to(tool_dir).parts[:-1]
            if _is_link(item) or item.name.startswith(".") or _SECRET_NAME.match(item.name):
                # Módulo Python com nome parecido (token.py) é código, não segredo.
                if item.suffix == ".py" and _is_regular(item) and not item.name.startswith("."):
                    files.append(item)
                else:
                    ignored.append(item)
            elif item.is_dir():
                if item.name in _SKIPPED_FOLDERS:
                    ignored.append(item)
                else:
                    visit(item)
            elif item.is_file() and (
                item.suffix.lower() in _SUFFIXES
                or (in_tests and item.suffix.lower() in _TEST_DATA_SUFFIXES)
            ):
                files.append(item)
            else:
                ignored.append(item)

    visit(tool_dir)
    return files, ignored


def _constant(node: ast.AST | None) -> object:
    return node.value if isinstance(node, ast.Constant) else None


class _Analyzer:
    def __init__(self, tool_dir: Path, kit_dir: Path) -> None:
        self.tool_dir = tool_dir
        self.tool_id = tool_dir.name
        self.roots = {self.tool_id: tool_dir, KIT: kit_dir}
        self.modules: dict[str, _Module] = {}
        self.problems: dict[tuple[str, int, str], str] = {}
        self.exportable = set(_source_files(tool_dir)[0])

    def report(self, label: str, line: int, text: str, detail: str = "") -> None:
        where = f"{label}:{line}" if line else label
        self.problems.setdefault((label, line, text), f"{where}: {text}{detail}")

    # Localização e leitura

    def locate(self, name: str) -> Path | None:
        top, *parts = name.split(".")
        folder = self.roots[top].joinpath(*parts)
        package = folder / "__init__.py"
        if _exists_exactly(package) and (not parts or folder.name in os.listdir(folder.parent)):
            return package
        module = folder.parent / f"{folder.name}.py"
        return module if parts and _exists_exactly(module) else None

    def label(self, name: str, file: Path) -> str:
        top = name.split(".")[0]
        return f"{top}/{file.relative_to(self.roots[top]).as_posix()}"

    def load(self, name: str) -> _Module | None:
        if name in self.modules:
            return self.modules[name]
        file = self.locate(name)
        if file is None:
            return None
        module = _Module(name, self.label(name, file), file)
        self.modules[name] = module
        if name.split(".")[0] == self.tool_id and file not in self.exportable:
            self.report(module.label, 0, "o módulo é usado, mas fica fora da cópia pelo nome")
        package = name if file.name == "__init__.py" else name.rpartition(".")[0]
        self.parse(module, file.read_bytes(), package)
        return module

    def parse(self, module: _Module, source: bytes | str, package: str, offset: int = 0) -> None:
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError) as error:
            line = (getattr(error, "lineno", None) or 0) + offset
            self.report(module.label, line, "código Python inválido")
            return
        nodes = list(ast.walk(tree))
        module.bound = _bound_names(nodes)
        loaders, functions = {"importlib"}, {"__import__"}
        for node in nodes:
            if isinstance(node, ast.Import):
                loaders.update(a.asname for a in node.names if a.name == "importlib" and a.asname)
            elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
                functions.update(
                    a.asname or a.name for a in node.names if a.name == "import_module"
                )

        for node in nodes:
            line = getattr(node, "lineno", 0) + offset
            if isinstance(node, ast.Import):
                module.refs.extend(_Ref(line, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names = tuple(alias.name for alias in node.names)
                self.add(module, line, package, node.level, node.module or "", names)
            elif isinstance(node, ast.Call):
                self.dynamic(module, node, line, package, loaders, functions)

    def add(
        self,
        module: _Module,
        line: int,
        package: str,
        level: int,
        target: str,
        names: tuple[str, ...],
    ) -> None:
        if level:
            parts = package.split(".") if package else []
            if level > len(parts):
                self.report(module.label, line, "import relativo sai da pasta do pacote")
                return
            base = parts[: len(parts) - level + 1]
            target = ".".join([*base, target] if target else base)
        module.refs.append(_Ref(line, target, names, bool(level)))

    def dynamic(
        self,
        module: _Module,
        call: ast.Call,
        line: int,
        package: str,
        loaders: set[str],
        functions: set[str],
    ) -> None:
        function = call.func
        if isinstance(function, ast.Name) and function.id in functions:
            builtin = function.id == "__import__"
        elif isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name):
            builtin = function.attr == "__import__" and function.value.id == "builtins"
            if not builtin and not (
                function.attr == "import_module" and function.value.id in loaders
            ):
                return
        else:
            return

        def argument(position: int, keyword: str) -> ast.AST | None:
            if len(call.args) > position:
                return call.args[position]
            return next((k.value for k in call.keywords if k.arg == keyword), None)

        name = _constant(argument(0, "name"))
        level: object = 0
        names: tuple[str, ...] = ()
        known = isinstance(name, str) and bool(name)
        if known and builtin:
            level_node, from_node = argument(4, "level"), argument(3, "fromlist")
            level = _constant(level_node) if level_node else 0
            if isinstance(from_node, (ast.Tuple, ast.List)):
                values = [_constant(item) for item in from_node.elts]
                known = all(isinstance(value, str) for value in values)
                names = tuple(str(value) for value in values)
            elif from_node is not None:
                known = isinstance(from_node, ast.Constant) and not from_node.value
        elif known and str(name).startswith("."):
            base = argument(1, "package")
            known = isinstance(base, ast.Name) and base.id == "__package__"
            level = len(str(name)) - len(str(name).lstrip("."))
        if not known or not isinstance(level, int):
            self.report(
                module.label, line, "import dinâmico com nome calculado; escreva o nome literal"
            )
            return
        self.add(module, line, package, level, str(name).lstrip("."), names)

    # Percurso

    def walk(
        self,
        roots: Iterable[str],
        *,
        allow_qt: bool,
        report: Callable[..., None] | None = None,
        stop: str = "",
    ) -> tuple[dict[str, _Module], list[_External]]:
        """Segue os imports a partir de ``roots``. Sem ``report``, só descobre o alcance."""
        tell = report or (lambda *_args: None)
        reached: dict[str, _Module] = {}
        came_from: dict[str, str] = {}
        externals: list[_External] = []
        queue: list[str] = []

        def visit(name: str, origin: str = "") -> None:
            parts = name.split(".")
            for size in range(1, len(parts) + 1):
                prefix = ".".join(parts[:size])
                if prefix in reached or prefix == stop:
                    continue
                module = self.modules.get(prefix) or self.load(prefix)
                if module is not None:
                    reached[prefix] = module
                    came_from[prefix] = origin
                    queue.append(prefix)

        def path_to(name: str) -> str:
            chain = [name]
            while came_from.get(chain[-1]):
                chain.append(came_from[chain[-1]])
            labels = [reached[item].label for item in reversed(chain)]
            return f" (alcançado por {' -> '.join(labels)})" if len(labels) > 1 else ""

        for root in roots:
            if root in self.modules and self.modules[root].file is None:  # exemplo do README
                reached[root] = self.modules[root]
                queue.append(root)
            else:
                visit(root)
        while queue:
            name = queue.pop(0)
            module = reached[name]
            for ref in module.refs:
                top = ref.module.split(".")[0]
                where = (module.label, ref.line)
                if top == "featherbox":
                    own = f"featherbox.tools.{self.tool_id}"
                    hint = (
                        "; use import relativo, como `from .logic import ...`"
                        if f"{ref.module}.".startswith(f"{own}.") or self.tool_id in ref.names
                        else ", que não vai junto na exportação"
                    )
                    tell(*where, f"importa {ref.module}{hint}", path_to(name))
                elif top in QT_PACKAGES and not allow_qt:
                    tell(*where, f"importa {ref.module}; só a tela (ui.py) pode", path_to(name))
                elif top == self.tool_id and not ref.relative and module.file is not None:
                    tell(*where, f"importa {ref.module}; use import relativo", path_to(name))
                elif top in self.roots:
                    for target in self.targets(ref, where, tell):
                        if not allow_qt and f"{target}.".startswith(f"{KIT_QT}."):
                            text = f"importa {KIT_QT}; só a tela (ui.py) pode"
                            tell(*where, text, path_to(name))
                        elif not allow_qt and target == f"{self.tool_id}.ui":
                            tell(*where, "a lógica não pode importar a tela (ui.py)", path_to(name))
                        else:
                            visit(target, name)
                elif top not in sys.stdlib_module_names:
                    externals.append(_External(module, ref.line, top))
        return reached, externals

    def targets(self, ref: _Ref, where: tuple[str, int], tell: Callable[..., None]) -> list[str]:
        file = self.locate(ref.module)
        if file is None:
            tell(*where, f"importa {ref.module}, que não existe")
            return []
        found = [ref.module]
        if file.name == "__init__.py":
            package = self.load(ref.module)
            for name in ref.names:
                if self.locate(f"{ref.module}.{name}"):
                    found.append(f"{ref.module}.{name}")
                elif (
                    package is not None
                    and package.bound is not None
                    and name != "*"
                    and not name.startswith("__")
                    and name not in package.bound
                ):
                    tell(*where, f"importa {ref.module}.{name}, que não existe")
        return found


def _bound_names(nodes: Sequence[ast.AST]) -> set[str] | None:
    names: set[str] = set()
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "__getattr__":
                return None
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    return None
                names.add(alias.asname or alias.name.split(".")[0])
    return names


# --- Requisitos ----------------------------------------------------------------------------------


def _parse_requirement(text: str) -> Requirement | None:
    match = _REQUIREMENT.match(text)
    return Requirement(normalize(match[1]), match[3], text) if match else None


def _tool_requirements(analyzer: _Analyzer) -> list[Requirement]:
    file = analyzer.tool_dir / "requirements.txt"
    label = f"{analyzer.tool_id}/requirements.txt"
    if not _is_regular(file):
        return []
    found = []
    for number, raw in enumerate(_read(file, analyzer, label).splitlines(), 1):
        text = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not text:
            continue
        requirement = _parse_requirement(text)
        if requirement is None:
            analyzer.report(label, number, f"use versão fixa com ==, não {text!r}")
        elif requirement.name.startswith(("pyside6", "shiboken6")):
            analyzer.report(label, number, "o PySide6 é da tela e não entra nos requisitos")
        else:
            found.append(requirement)
    return found


def _read(file: Path, analyzer: _Analyzer, label: str) -> str:
    try:
        return file.read_text("utf-8-sig")
    except UnicodeDecodeError:
        analyzer.report(label, 0, "o arquivo não está em UTF-8")
        return ""


def _provided(name: str) -> set[str] | None:
    """Nomes importáveis de um pacote instalado; None se ele não está instalado."""
    try:
        dist = distribution(name)
    except PackageNotFoundError:
        return None
    names = set((dist.read_text("top_level.txt") or "").split())
    for file in dist.files or []:
        if file.suffix in (".py", ".pyd", ".so"):
            names.add(file.parts[0] if len(file.parts) > 1 else file.name.split(".")[0])
    return names


class _Requirements:
    def __init__(self, analyzer: _Analyzer, kit_dir: Path) -> None:
        self.analyzer = analyzer
        self.versions: dict[str, tuple[str, str]] = {}
        self.table: dict[str, str] = {}
        table = kit_dir / "dependencias.toml"
        try:
            self.table = tomllib.loads(table.read_text("utf-8-sig"))["importacoes"]
        except (OSError, KeyError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            analyzer.report(f"{KIT}/dependencias.toml", 0, "tabela de dependências ilegível")
        self.declared = _tool_requirements(analyzer)
        for requirement in self.declared:
            self.check_version(requirement, f"{analyzer.tool_id}/requirements.txt")
        provided = [_provided(requirement.name) for requirement in self.declared]
        self.all_installed = None not in provided
        self.importable = set().union(*(names for names in provided if names))

    def check_version(self, requirement: Requirement, origin: str) -> None:
        version, first = self.versions.setdefault(requirement.name, (requirement.version, origin))
        if version != requirement.version:
            self.analyzer.report(
                origin,
                0,
                f"{requirement.name}=={requirement.version} diverge de {version}, em {first}",
            )

    def from_kit(self, external: _External) -> Requirement | None:
        requirement = _parse_requirement(str(self.table.get(external.package, "")))
        if requirement is None:
            self.analyzer.report(
                external.module.label,
                external.line,
                f"importa {external.package}, ausente de {KIT}/dependencias.toml",
            )
            return None
        self.check_version(requirement, f"{KIT}/dependencias.toml")
        return requirement

    def collect(self, externals: Iterable[_External], *, screen: bool) -> dict[str, Requirement]:
        found: dict[str, Requirement] = {}
        for external in externals:
            in_kit = external.module.name.split(".")[0] == KIT
            if in_kit or (screen and external.package in self.table):
                if requirement := self.from_kit(external):
                    found[requirement.name] = requirement
            elif external.package not in self.importable and (
                self.all_installed or importlib.util.find_spec(external.package) is not None
            ):
                self.analyzer.report(
                    external.module.label,
                    external.line,
                    f"importa {external.package}, que nenhum pacote de requirements.txt fornece",
                )
        return found


# --- Formato -------------------------------------------------------------------------------------


def readme_section(text: str) -> tuple[str, str | None, int]:
    """(seção "Usar em outro projeto", primeiro bloco python dela, linha anterior ao código)."""
    section: list[str] = []
    code: list[str] = []
    start = 0
    inside = False
    fence = ""
    capturing = finished = False
    for number, line in enumerate(text.splitlines(), 1):
        opening = re.match(r"^(`{3,}|~{3,})\s*(\w*)", line)
        if not fence and re.match(r"^##?\s", line):
            inside = line.strip() == EXAMPLE_HEADING
            continue
        if inside:
            section.append(line)
        if opening and not fence:
            fence = opening[1]
            capturing = inside and not start and opening[2].lower() in ("python", "py")
            if capturing:
                start = number
        elif fence and line.strip().startswith(fence) and not line.strip().strip(fence[0]):
            fence = ""
            finished = finished or capturing
            capturing = False
        elif capturing:
            code.append(line)
    example = "\n".join(code) + "\n" if finished and "".join(code).strip() else None
    return "\n".join(section).strip(), example, start


def _check_format(analyzer: _Analyzer) -> None:
    tool_dir, tool_id = analyzer.tool_dir, analyzer.tool_id
    for name in REQUIRED_FILES:
        if not _is_regular(tool_dir / name):
            analyzer.report(f"{tool_id}/{name}", 0, "arquivo obrigatório ausente")
    if tool_id in sys.stdlib_module_names:
        analyzer.report(tool_id, 0, "o id esconderia um módulo da biblioteca padrão do Python")
    if _is_regular(tool_dir / "tool.toml"):
        try:
            manifest = load_manifest(tool_dir)
        except ManifestError as error:
            analyzer.report(f"{tool_id}/tool.toml", 0, str(error))
        else:
            if _is_regular(tool_dir / "ui.py") and not manifest.entry.startswith("ui:"):
                analyzer.report(f"{tool_id}/tool.toml", 0, "entry deve apontar para ui.py")
    app_test = analyzer.load(f"{tool_id}.tests.test_ui")
    for ref in app_test.refs if app_test else []:
        if f"{ref.module}.".startswith(f"featherbox.tools.{tool_id}.") or (
            ref.module == "featherbox.tools" and tool_id in ref.names
        ):
            text = f"importa {ref.module}; use import relativo, como `from ..ui import ...`"
            analyzer.report(app_test.label, ref.line, text)


def _load_example(analyzer: _Analyzer) -> str | None:
    file = analyzer.tool_dir / "README.md"
    label = f"{analyzer.tool_id}/README.md"
    if not _is_regular(file):
        return None
    _, example, start = readme_section(_read(file, analyzer, label))
    if example is None:
        analyzer.report(label, 0, f'falta um bloco python na seção "{EXAMPLE_HEADING}"')
        return None
    module = _Module("README.md", label)
    analyzer.modules[module.name] = module
    analyzer.parse(module, example, "", start)
    return module.name


def closure(tool_dir: Path, kit_dir: Path) -> Closure:
    """Separa o que a lógica, a tela e os testes alcançam e junta os problemas achados."""
    analyzer = _Analyzer(tool_dir, kit_dir)
    tool_id, ui = analyzer.tool_id, f"{tool_dir.name}.ui"
    _check_format(analyzer)
    example = _load_example(analyzer)
    requirements = _Requirements(analyzer, kit_dir)

    code: list[str] = []
    tests: list[str] = []
    for file in sorted(analyzer.exportable):
        relative = file.relative_to(tool_dir)
        if file.suffix != ".py" or relative.as_posix() == APP_TEST:
            continue
        parts = relative.with_suffix("").parts
        name = ".".join((tool_id, *(parts[:-1] if parts[-1] == "__init__" else parts)))
        (tests if parts[0] == "tests" else code).append(name)

    entries = [n for n in code if n in (tool_id, f"{tool_id}.logic", f"{tool_id}.cli")]
    core, _ = analyzer.walk(entries, allow_qt=True, stop=ui)
    screen_reach, _ = analyzer.walk([ui], allow_qt=True)
    # Módulo que ninguém importa (um processo filho, por exemplo) segue as regras da lógica.
    roots = entries + [n for n in code if n not in core and n not in screen_reach]

    # O exemplo do README roda só com requirements.txt, então conta como lógica.
    logic, logic_external = analyzer.walk(
        [*roots, *([example] if example else [])], allow_qt=False, report=analyzer.report
    )
    screen_roots = [ui, SCREEN_HOST] if ui in screen_reach else []
    if screen_roots and analyzer.locate(SCREEN_HOST) is None:
        analyzer.report(f"{KIT}/qt/host.py", 0, "falta no kit; sem ele a tela não abre fora do app")
    screen, screen_external = analyzer.walk(screen_roots, allow_qt=True, report=analyzer.report)
    tested, tests_external = analyzer.walk(tests, allow_qt=False, report=analyzer.report)

    logic_requirements = {item.name: item for item in requirements.declared}
    for name, item in requirements.collect(logic_external, screen=False).items():
        logic_requirements.setdefault(name, item)
    screen_requirements = requirements.collect(
        (e for e in screen_external if e.module.name not in logic), screen=True
    )
    tests_requirements = requirements.collect(
        (
            e
            for e in tests_external
            if e.module.name not in logic and e.package not in TEST_PACKAGES
        ),
        screen=False,
    )

    def group(modules: dict[str, _Module], items: dict[str, Requirement], *without) -> Group:
        files = {m.file for n, m in modules.items() if m.file and all(n not in w for w in without)}
        kept = [r for n, r in items.items() if items is logic_requirements or n not in known]
        return Group(tuple(sorted(files)), tuple(sorted(kept, key=lambda r: r.name)))

    known = set(logic_requirements)
    return Closure(
        logic=group(logic, logic_requirements),
        screen=group(screen, screen_requirements, logic),
        tests=group(tested, tests_requirements, logic),
        problems=list(analyzer.problems.values()),
    )


def check(tool_dir: Path, kit_dir: Path) -> list[str]:
    """Problemas que impedem a exportação, com arquivo e linha. Lista vazia: tudo certo."""
    return closure(tool_dir, kit_dir).problems


# --- Licenças ------------------------------------------------------------------------------------


def _notices() -> ModuleType:
    """scripts/gerar_avisos.py já sabe as licenças que os metadados não informam bem."""
    file = ROOT / "scripts" / "gerar_avisos.py"
    spec = importlib.util.spec_from_file_location("gerar_avisos", file)
    if spec is None or spec.loader is None or not file.is_file():
        raise ExportError(f"Não encontrei {file}, necessário para reunir as licenças.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _license_name(dist: Distribution, notices: ModuleType) -> str:
    name = normalize(dist.metadata["Name"])
    if name in notices.OVERRIDES:
        return notices.OVERRIDES[name]
    for key in ("License-Expression", "License"):
        text = (dist.metadata.get(key) or "").strip()
        if text and "\n" not in text and len(text) <= 60:
            return notices.SPELLING.get(text, text)
    kinds = [
        value.rpartition(" :: ")[2]
        for value in dist.metadata.get_all("Classifier") or []
        if value.startswith("License ::")
    ]
    return ", ".join(kinds) or "não identificada; veja o texto abaixo"


def _license_texts(dist: Distribution, notices: ModuleType) -> list[tuple[str, str]]:
    files = [(name, path) for name, path in notices._license_files(dist) if path.is_file()]
    name = normalize(dist.metadata["Name"])
    if not files and name in notices.FALLBACK_TEXT:
        text = notices.FALLBACK_TEXT[name]
        files = [(text, notices.TEXTS / text)]
    return [(name, path.read_text("utf-8", errors="replace").strip()) for name, path in files]


def _dependencies(requirement: str) -> tuple[str, set[str], str]:
    """(nome, extras pedidos, condição) de uma linha Requires-Dist ou de requirements."""
    spec, _, marker = requirement.partition(";")
    match = re.match(r"\s*([A-Za-z0-9._-]+)\s*(?:\[([^\]]*)\])?", spec)
    if match is None:
        return "", set(), ""
    extras = {item.strip() for item in (match[2] or "").split(",") if item.strip()}
    return normalize(match[1]), extras, marker.strip()


def dependencies_document(groups: Sequence[tuple[str, Sequence[Requirement]]]) -> str:
    """Versão e licença de cada requisito e do que ele instala, seguidas dos textos."""
    notices = _notices()
    uses: dict[str, list[str]] = {}
    notes: dict[str, str] = {}
    pinned: dict[str, str] = {}
    for use, requirements in groups:
        queue = [_dependencies(item.text) for item in requirements]
        pinned.update({item.name: item.version for item in requirements})
        seen: set[tuple[str, str]] = set()
        while queue:
            name, extras, marker = queue.pop(0)
            fresh = {extra for extra in {"", *extras} if (name, extra) not in seen}
            if not name or not fresh:
                continue
            seen.update((name, extra) for extra in fresh)
            if use not in uses.setdefault(name, []):
                uses[name].append(use)
            if marker:
                notes.setdefault(name, marker)
            try:
                children = distribution(name).requires or []
            except PackageNotFoundError:
                continue
            for child in map(_dependencies, children):
                wanted = re.findall(r"extra\s*==\s*[\"']([^\"']+)", child[2])
                if not wanted or fresh & set(wanted):
                    queue.append(child)

    rows, texts = [], []
    for name in sorted(uses):
        version = pinned.get(name, "")
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            found = "não verificada"
            if name in notes:
                found += f" (só instala se {notes[name].replace('|', '/')})"
        else:
            if version and dist.version != version:
                found = f"não verificada (conferida só a versão {dist.version})"
            else:
                version, found = dist.version, _license_name(dist, notices)
                contents = _license_texts(dist, notices)
                texts += [(f"{name} {version}: {file}", text) for file, text in contents]
                if not contents:
                    found += " (o pacote não traz o texto)"
        rows.append(f"| {name} | {version or '-'} | {found} | {', '.join(uses[name])} |")

    lines = ["# Licenças das dependências", ""]
    if not rows:
        return "\n".join([*lines, "Esta ferramenta só usa a biblioteca padrão do Python.", ""])
    lines += [
        "Estes pacotes não acompanham a pasta: são instalados pelos arquivos de requisitos. As",
        "licenças vêm dos pacotes instalados onde a exportação foi feita.",
        "",
        "| Pacote | Versão | Licença | Usado em |",
        "|---|---|---|---|",
        *rows,
        "",
        "## Textos",
        "",
    ]
    for title, text in texts:
        fence = "~" * (max((len(run) for run in re.findall(r"~+", text)), default=0) + 4)
        lines += [f"### {title}", "", f"{fence}text", text, fence, ""]
    return "\n".join(lines)


# --- Exportação ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Exported:
    folder: Path
    files: list[str]
    ignored: list[str]  # estavam na pasta da ferramenta e não foram copiados


def discover(root: Path = ROOT) -> dict[str, Path]:
    """{id: pasta} das ferramentas do repositório."""
    tools = root / "featherbox" / "tools"
    return {
        folder.name: folder
        for folder in (sorted(tools.iterdir()) if tools.is_dir() else [])
        if not _is_link(folder) and (folder / "tool.toml").is_file()
    }


def _pytest_requirement(root: Path) -> str:
    project = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]
    for text in project["optional-dependencies"]["dev"]:
        requirement = _parse_requirement(text)
        if requirement and requirement.name == "pytest":
            return text
    raise ExportError("O pyproject.toml não fixa a versão do pytest.")


def _check_destination(destination: Path, root: Path) -> Path:
    if _is_link(destination):
        raise ExportError(f"O destino é um atalho para outra pasta: {destination}")
    target = destination.resolve()
    for name in ("featherbox", KIT):
        if target.is_relative_to((root / name).resolve()):
            raise ExportError(f"O destino não pode ficar dentro de {name}/.")
    if target.exists():
        if not target.is_dir():
            raise ExportError(f"O destino é um arquivo: {target}")
        if any(target.iterdir()):
            raise ExportError(
                f"A pasta de destino não está vazia: {target}\n"
                "Escolha uma pasta nova; nada foi copiado nem apagado."
            )
    if target.parent == target:
        raise ExportError("O destino não pode ser a raiz do disco.")
    return target


def _requirements_text(lines: Iterable[str]) -> str:
    return "\n".join(["# Gerado por `featherbox exportar`.", *lines, ""])


def _contents(
    tool_dir: Path, root: Path, result: Closure
) -> tuple[dict[str, Path | str], list[str]]:
    """O que vai para o destino: {caminho relativo: arquivo de origem ou texto}."""
    tool_id, kit_dir = tool_dir.name, root / KIT
    contents: dict[str, Path | str] = {}
    sources, ignored = _source_files(tool_dir)
    for file in sources:
        relative = file.relative_to(tool_dir).as_posix()
        if relative != APP_TEST:
            contents[f"{tool_id}/{relative}"] = file
    if _is_regular(tool_dir / "LICENCAS.md"):
        contents[f"LICENCAS/{tool_id}.md"] = tool_dir / "LICENCAS.md"

    kit_files = {
        file
        for group in (result.logic, result.screen, result.tests)
        for file in group.files
        if file.is_relative_to(kit_dir)
    }
    for folder in {file.parent for file in kit_files}:
        if _is_regular(folder / "LICENCAS.md"):
            kit_files.add(folder / "LICENCAS.md")
            name = "-".join(folder.relative_to(kit_dir).parts) or "geral"
            contents[f"LICENCAS/kit-{name}.md"] = folder / "LICENCAS.md"
    for file in kit_files:
        contents[f"{KIT}/{file.relative_to(kit_dir).as_posix()}"] = file

    has_screen = _is_regular(tool_dir / "ui.py")
    pytest_line = _pytest_requirement(root)
    contents["requirements.txt"] = _requirements_text(r.text for r in result.logic.requirements)
    if has_screen:
        contents["requirements-tela.txt"] = _requirements_text(
            ["-r requirements.txt", *(r.text for r in result.screen.requirements)]
        )
    contents["requirements-testes.txt"] = _requirements_text(
        ["-r requirements.txt", *(r.text for r in result.tests.requirements), pytest_line]
    )
    pytest_requirement = _parse_requirement(pytest_line)
    tests = [*result.tests.requirements, *([pytest_requirement] if pytest_requirement else [])]
    contents["LICENCAS/Featherbox.txt"] = root / "LICENSE"
    contents["LICENCAS/dependencias.md"] = dependencies_document(
        [
            ("lógica", result.logic.requirements),
            ("tela", result.screen.requirements),
            ("testes", tests),
        ]
    )
    # A janela avulsa do kit também importa ai.py; só interessa se a lógica usa IA.
    uses_ai = kit_dir / "ai.py" in result.logic.files
    contents["README.md"] = _readme(tool_dir, contents, has_screen, uses_ai)
    return contents, [item.relative_to(tool_dir).as_posix() for item in ignored]


def _readme(
    tool_dir: Path, contents: dict[str, Path | str], has_screen: bool, uses_ai: bool
) -> str:
    manifest = load_manifest(tool_dir)
    tool_id = manifest.id
    section, _, _ = readme_section((tool_dir / "README.md").read_text("utf-8-sig"))
    has_kit = any(name.startswith(f"{KIT}/") for name in contents)
    folders = f"`{tool_id}/` e `{KIT}/`" if has_kit else f"`{tool_id}/`"
    parts = [
        f"# {manifest.name}",
        manifest.description,
        "Exportada do Featherbox. Funciona sem ele: precisa só do Python 3.12 ou mais novo e do "
        "que está nos arquivos de requisitos.",
        "## Experimentar aqui",
        f"```text\npython -m pip install -r requirements.txt\npython -m {tool_id}.cli --help\n```",
        "Para rodar os testes:",
        "```text\npython -m pip install -r requirements-testes.txt\n"
        f"python -m pytest {tool_id}\n```",
        "## Levar para o seu projeto",
        f"1. Copie {folders} para a pasta de onde o seu programa importa os módulos (em geral, a "
        "raiz do projeto).\n"
        "2. Junte as linhas de `requirements.txt` às do seu projeto.\n"
        "3. Mantenha a pasta `LICENCAS/` junto se for distribuir o código.",
    ]
    if has_kit:
        parts.append(
            f"Se o projeto já tem `{KIT}/` de outra ferramenta exportada, acrescente os arquivos "
            "que faltam. Se algum já existir com conteúdo diferente, fique com o da exportação "
            "mais nova e rode os testes das duas ferramentas."
        )
    parts += ["## Exemplo", section]
    if uses_ai:
        parts += [
            "## Usar outra IA",
            "A ferramenta não depende de um fornecedor. Ela aceita qualquer objeto com o método "
            f"`chat` descrito em `{KIT}/ai.py` (`AIClient`):",
            f"```text\nfrom {KIT}.ai import ChatResult\n\n\n"
            "class MinhaIA:\n"
            "    async def chat(self, messages, *, model=None, json_mode=False,\n"
            "                   reasoning_effort=None, temperature=None, max_tokens=None):\n"
            "        resposta = await meu_servico(messages)\n"
            "        return ChatResult(content=resposta)\n```",
            f"Em caso de falha, levante `AIError` ou uma das classes derivadas de `{KIT}/ai.py`: "
            "a ferramenta já sabe tratá-las.",
        ]
    if has_screen:
        logic = ast.parse((tool_dir / "logic.py").read_text("utf-8-sig"))
        # A tela precisa achar o modelo que a linha de comando e o próprio app já baixaram.
        finds_models = any(
            isinstance(node, ast.FunctionDef) and node.name == MODELS_FUNCTION
            for node in logic.body
        )
        logic_import = f"from {tool_id}.logic import {MODELS_FUNCTION}\n" if finds_models else ""
        models_dir = f", models_dir={MODELS_FUNCTION}()" if finds_models else ""
        page = manifest.entry.partition(":")[2]
        parts += [
            "## Tela (opcional)",
            "A tela usa PySide6 e fica separada da lógica. Para abrir em uma janela própria:",
            "```text\npython -m pip install -r requirements-tela.txt\n```",
            f"```text\nfrom {KIT}.qt.host import StandaloneContext, run_page\n"
            f"{logic_import}from {tool_id}.ui import {page}\n\n"
            'if __name__ == "__main__":\n'
            f'    context = StandaloneContext("{tool_id}"{models_dir})\n'
            f"    run_page({page}, context)\n```",
            f"Se não quiser a tela, apague `{tool_id}/ui.py`, `{KIT}/qt/` e "
            "`requirements-tela.txt`. A lógica e a linha de comando continuam funcionando.",
        ]
    parts += [
        "## Licenças",
        "O código do Featherbox é MIT (`LICENCAS/Featherbox.txt`). A pasta `LICENCAS/` também "
        "lista a licença de cada dependência e, quando houver, a de código derivado e modelos.",
    ]
    return "\n\n".join(parts) + "\n"


def _rename(source: Path, target: Path) -> None:
    """No Windows o antivírus pode segurar arquivos recém-gravados por um instante."""
    for wait in (0.1, 0.3, 1.0):
        try:
            return os.rename(source, target)
        except PermissionError:
            time.sleep(wait)
    os.rename(source, target)


def _publish(contents: dict[str, Path | str], target: Path) -> None:
    """Monta ao lado do destino e renomeia no fim: ou aparece tudo, ou nada."""
    missing = [p for p in (target.parent, *target.parent.parents) if not p.exists()]
    staging = target.parent / f".exportando-{secrets.token_hex(6)}"
    was_empty_folder = target.is_dir()
    try:
        staging.mkdir(parents=True)
        for relative, source in sorted(contents.items()):
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(source, Path):
                shutil.copyfile(source, path)
            else:
                path.write_text(source, "utf-8", newline="\n")
        if was_empty_folder:
            target.rmdir()  # falha se alguém pôs algo lá nesse meio-tempo
        elif target.exists():
            raise ExportError(f"O destino passou a existir durante a cópia: {target}")
        try:
            _rename(staging, target)
        except BaseException:
            if was_empty_folder:
                target.mkdir(exist_ok=True)
            raise
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        for folder in missing:  # só as pastas criadas agora, e só se continuarem vazias
            try:
                folder.rmdir()
            except OSError:
                break
        raise


def export_tool(tool_id: str, destination: Path, root: Path = ROOT) -> Exported:
    """Copia a ferramenta para ``destination``, que precisa ser nova ou estar vazia."""
    if getattr(sys, "frozen", False):
        raise ExportError(
            "O executável não traz o código-fonte. Rode `python -m featherbox exportar` na pasta "
            "do repositório do Featherbox."
        )
    tools = discover(root)
    if not tools or not all((root / name).is_file() for name in ("pyproject.toml", "LICENSE")):
        raise ExportError("O comando exportar só funciona na pasta do repositório do Featherbox.")
    if tool_id not in tools:
        close = difflib.get_close_matches(tool_id, tools, n=3)
        hint = f"Você quis dizer: {', '.join(close)}?" if close else f"Há: {', '.join(tools)}."
        raise ExportError(f"Não existe ferramenta com o id {tool_id!r}. {hint}")
    target = _check_destination(destination, root)
    result = closure(tools[tool_id], root / KIT)
    if result.problems:
        listed = "\n".join(f"  - {problem}" for problem in result.problems)
        raise ExportError(f"{tool_id} ainda não está no formato exportável:\n{listed}")
    contents, ignored = _contents(tools[tool_id], root, result)
    _publish(contents, target)
    return Exported(target, sorted(contents), ignored)


# --- Linha de comando ----------------------------------------------------------------------------


class _Formatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, "Uso: ")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(2, "Informe a ferramenta e a pasta de destino. Ajuda: featherbox exportar -h\n")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="featherbox exportar",
        description="Copia uma ferramenta para usar em outro projeto, sem o Featherbox.",
        epilog="O destino precisa ser uma pasta nova ou vazia: nada é sobrescrito nem apagado.",
        formatter_class=_Formatter,
        add_help=False,
    )
    arguments = parser.add_argument_group("Argumentos")
    arguments.add_argument("ferramenta", help="id da ferramenta, por exemplo qr_code")
    arguments.add_argument("destino", help="pasta nova ou vazia que vai receber a cópia")
    options = parser.add_argument_group("Opções")
    options.add_argument("-h", "--help", action="help", help="mostra esta ajuda")
    return parser


def run(argv: Sequence[str], root: Path = ROOT) -> int:
    """0: exportou; 1: falha de disco; 2: pedido recusado, sem alterar nada."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    try:
        if not args.destino.strip():
            raise ExportError("Informe a pasta de destino.")
        exported = export_tool(args.ferramenta, Path(args.destino).expanduser(), root)
    except ExportError as error:
        print(error, file=sys.stderr)
        return 2
    except OSError as error:
        reason = error.strerror or type(error).__name__
        print(f"Não foi possível gravar em {args.destino}: {reason}", file=sys.stderr)
        return 1
    print(f"{args.ferramenta} exportada para {exported.folder}")
    print(f"Arquivos ({len(exported.files)}):")
    for name in exported.files:
        print(f"  {name}")
    if exported.ignored:
        print("Não copiados (ocultos, dados, links ou tipos desconhecidos):")
        for name in exported.ignored:
            print(f"  {name}")
    print("Comece pelo README.md da pasta exportada.")
    return 0
