"""Leitura da estrutura de uma pasta. Só nomes: o único conteúdo lido é o dos .gitignore."""

from __future__ import annotations

import os
import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from featherbox.tools.project_diagram.logic import DiagramError, Edge, Graph, Node

IGNORED_DIRS = frozenset(
    """.git .hg .svn node_modules bower_components __pycache__ .venv venv env .env dist build
    target out obj coverage vendor .idea .vscode .vs .gradle .next .nuxt .cache .tox .nox
    .pytest_cache .ruff_cache .mypy_cache .terraform .planning .claude""".split()
)
# Arquivos de segredo nem aparecem no diagrama (e nunca são abertos).
IGNORED_FILES = (
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "id_rsa*",
    "id_ed25519*",
    "credentials.json",
    "client_secret*.json",
    "token.json",
    "*.pyc",
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
)
MAX_GITIGNORE = 256 * 1024


@dataclass(frozen=True)
class Rule:
    base: str  # pasta do .gitignore, relativa à raiz ("" ou "a/b/")
    regex: re.Pattern[str]
    negated: bool
    dir_only: bool

    def matches(self, relative: str, is_dir: bool) -> bool:
        if self.dir_only and not is_dir:
            return False
        if not relative.startswith(self.base):
            return False
        return bool(self.regex.fullmatch(relative[len(self.base) :]))


_STAR, _DEEP = "*", "**"  # marcas na lista de pedaços; os demais já são expressão regular
MAX_DEEP = 2  # "**" por regra, contando o início livre de uma regra sem barra


def _pieces(pattern: str) -> list[str]:
    result, index = [], 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**/", index):
            result += [_DEEP, "(?:.*/)?"]
            index += 3
            continue
        if pattern.startswith("**", index):
            result += [_DEEP, ".*"]
            index += 2
            continue
        if char == "*":
            result.append(_STAR)
        elif char == "?":
            result.append("[^/]")
        elif char == "[" and (end := pattern.find("]", index + 2)) > 0:
            body = pattern[index + 1 : end].replace("\\", "\\\\")
            if body.startswith("!"):
                body = "^" + body[1:]
            result.append(f"[{body}]")
            index = end
        elif char == "\\" and index + 1 < len(pattern):
            index += 1
            result.append(re.escape(pattern[index]))
        else:
            result.append(re.escape(char))
        index += 1
    return result


def _translate(pattern: str, deep: int = 0) -> str | None:
    """Expressão regular da regra, ou None quando ela tem "**" demais.

    Vários "*" no mesmo nome fariam a busca testar todas as divisões possíveis, e uma regra hostil
    travaria o programa. Aqui cada "*" seguido de outro para na primeira posição que serve e não
    volta atrás, o que dá o mesmo resultado. O "**" não tem essa saída: por isso o limite.
    """
    pieces = _pieces(pattern)
    if deep + pieces.count(_DEEP) > MAX_DEEP:
        return None
    result, index = [], 0
    while index < len(pieces):
        piece = pieces[index]
        index += 1
        if piece == _DEEP:
            continue
        if piece != _STAR:
            result.append(piece)
            continue
        fixed = []
        while index < len(pieces) and pieces[index] not in (_STAR, _DEEP) and pieces[index] != "/":
            fixed.append(pieces[index])
            index += 1
        if index < len(pieces) and pieces[index] == _STAR:
            result.append(f"(?>[^/]*?{''.join(fixed)})")
        else:
            result.append(f"[^/]*{''.join(fixed)}")
    return "".join(result)


def parse_rules(lines: Iterable[str], base: str = "") -> list[Rule]:
    """Subconjunto das regras do .gitignore: !, /, *, ?, [..] e **. As demais são ignoradas."""
    rules = []
    for line in lines:
        line = line.rstrip("\r\n").rstrip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        line = line.lstrip("/")
        if not line:
            continue
        body = _translate(line, deep=not anchored)
        if body is None:
            continue
        if not anchored:
            body = "(?:.*/)?" + body
        try:
            regex = re.compile(body, re.IGNORECASE)
        except re.error:
            continue
        rules.append(Rule(base, regex, negated, dir_only))
    return rules


def is_ignored(rules: list[Rule], relative: str, is_dir: bool) -> bool:
    ignored = False
    for rule in rules:  # a última regra que casa decide
        if rule.matches(relative, is_dir):
            ignored = not rule.negated
    return ignored


def _builtin_ignored(name: str, is_dir: bool) -> bool:
    lowered = name.lower()
    if is_dir:
        return lowered in IGNORED_DIRS or lowered.endswith(".egg-info")
    return any(fnmatchcase(lowered, pattern) for pattern in IGNORED_FILES)


def _gitignore(folder: Path, base: str) -> list[Rule]:
    file = folder / ".gitignore"
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_GITIGNORE:
            return []
        return parse_rules(file.read_text("utf-8", errors="replace").splitlines(), base)
    except OSError:
        return []


def _children(folder: Path) -> list[tuple[str, bool]]:
    found = []
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                # Atalhos e junções não são seguidos: evitam ciclos e fuga da pasta escolhida.
                if entry.is_symlink() or os.path.isjunction(entry.path):
                    continue
                found.append((entry.name, entry.is_dir(follow_symlinks=False)))
            except OSError:
                continue
    return sorted(found, key=lambda item: (not item[1], item[0].casefold()))


@dataclass(frozen=True)
class ScanResult:
    graph: Graph
    folders: int
    files: int
    truncated: bool


def scan(
    root: Path,
    *,
    max_depth: int = 3,
    include_files: bool = True,
    files_per_folder: int = 8,
    max_nodes: int = 150,
    use_gitignore: bool = True,
    extra: str = "",
    direction: str = "LR",
) -> ScanResult:
    root = Path(root)
    if not root.is_dir():
        raise DiagramError("Escolha uma pasta existente.")
    if not 1 <= max_depth <= 10 or not 10 <= max_nodes <= 500:
        raise DiagramError("Profundidade ou limite de itens fora dos limites.")
    user_rules = parse_rules(part.strip() for part in re.split(r"[,\n]", extra))
    nodes = [Node("n0", f"{root.resolve().name or 'projeto'}/", "folder")]
    edges: list[Edge] = []
    folders = files = 0
    truncated = False

    def add(parent: str, label: str, kind: str) -> str | None:
        nonlocal truncated
        if len(nodes) >= max_nodes:
            truncated = True
            return None
        node = Node(f"n{len(nodes)}", label, kind)
        nodes.append(node)
        edges.append(Edge(parent, node.id))
        return node.id

    # Em largura: se o limite estourar, os níveis de cima continuam completos.
    queue = deque([(root, "", "n0", 1, [])])
    while queue:
        folder, relative, node_id, depth, inherited = queue.popleft()
        rules = inherited + (_gitignore(folder, relative) if use_gitignore else [])
        try:
            children = _children(folder)
        except OSError:
            if relative == "":
                raise DiagramError("Sem permissão para ler a pasta.") from None
            continue
        shown_files = hidden_files = 0
        for name, is_dir in children:
            path = relative + name
            if _builtin_ignored(name, is_dir) or is_ignored(rules + user_rules, path, is_dir):
                continue
            if is_dir:
                child = add(node_id, f"{name}/", "folder")
                if child is None:
                    continue
                folders += 1
                if depth < max_depth:
                    queue.append((folder / name, path + "/", child, depth + 1, rules))
            elif include_files:
                if shown_files >= files_per_folder:
                    hidden_files += 1
                elif add(node_id, name, "file") is not None:
                    shown_files += 1
                    files += 1
        if hidden_files and add(node_id, f"+{hidden_files} arquivo(s)", "more") is not None:
            files += hidden_files
    return ScanResult(Graph(direction, nodes, edges), folders, files, truncated)
