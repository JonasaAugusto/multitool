"""Leitura da estrutura de uma pasta. Só nomes: o único conteúdo lido é o dos .gitignore."""

from __future__ import annotations

import codecs
import os
import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from .logic import DiagramError, Edge, Graph, Node, clean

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


def is_ignored(rules: list[Rule], relative: str, is_dir: bool, ignored: bool = False) -> bool:
    """``ignored`` é a decisão das regras anteriores, que estas podem mudar."""
    for rule in rules:  # a última regra que casa decide
        if rule.matches(relative, is_dir):
            ignored = not rule.negated
    return ignored


def _builtin_ignored(name: str, is_dir: bool) -> bool:
    lowered = name.lower()
    if is_dir:
        return lowered in IGNORED_DIRS or lowered.endswith(".egg-info")
    return any(fnmatchcase(lowered, pattern) for pattern in IGNORED_FILES)


class UnreadableRules(DiagramError):
    """Há um .gitignore, mas as regras dele não puderam ser lidas."""


def _decode(data: bytes) -> str:
    """O Bloco de Notas grava UTF-8 com BOM; o PowerShell antigo, UTF-16; editores velhos, ANSI."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")
    if "\0" in text:  # UTF-16 sem BOM ou arquivo que não é texto
        raise ValueError
    return text


def _gitignore(folder: Path, base: str) -> list[Rule]:
    file = folder / ".gitignore"
    try:
        if not os.path.lexists(file) or file.is_dir():
            return []
        if file.is_symlink() or file.stat().st_size > MAX_GITIGNORE:
            raise UnreadableRules
        with open(file, "rb") as stream:
            return parse_rules(_decode(stream.read()).splitlines(), base)
    except (OSError, ValueError):  # inclui UnreadableRules
        raise UnreadableRules(
            "Não foi possível ler um .gitignore que vale para a pasta, e sem ele não se "
            "sabe o que deve ficar de fora. Salve o arquivo em UTF-8 e tente de novo."
        ) from None


def _repository_rules(root: Path) -> tuple[str, list[Rule]]:
    """Caminho da pasta dentro do repositório ("" ou "a/b/") e as regras das pastas acima dela.

    Fora de um repositório, ou na raiz dele, não há nada acima a respeitar.
    """
    top = next((p for p in (root, *root.parents) if os.path.lexists(p / ".git")), root)
    relative, rules = "", []
    for part in root.relative_to(top).parts:
        rules += _gitignore(top / relative, relative)
        if is_ignored(rules, relative + part, True):
            raise DiagramError(
                "A pasta escolhida está excluída pelo .gitignore do repositório dela."
            )
        relative += f"{part}/"
    return relative, rules


class ReadCancelled(DiagramError):
    """Quem chamou desistiu da leitura."""


def _check(stop: Callable[[], bool]) -> None:
    if stop():
        raise ReadCancelled("Leitura cancelada.")


def _children(folder: Path, stop: Callable[[], bool]) -> list[tuple[str, bool]]:
    found = []
    with os.scandir(folder) as entries:
        for entry in entries:
            _check(stop)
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
    warnings: tuple[str, ...] = ()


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
    stop: Callable[[], bool] = lambda: False,
) -> ScanResult:
    """``stop`` é consultada a cada item, e True encerra a leitura com ``ReadCancelled``."""
    root = Path(root)
    if not root.is_dir():
        raise DiagramError("Escolha uma pasta existente.")
    if not 1 <= max_depth <= 10 or not 10 <= max_nodes <= 500:
        raise DiagramError("Profundidade ou limite de itens fora dos limites.")
    offset, above = _repository_rules(root.resolve()) if use_gitignore else ("", [])
    user_rules = parse_rules(part.strip() for part in re.split(r"[,\n]", extra))
    nodes = [Node("n0", f"{root.resolve().name or 'projeto'}/", "folder")]
    edges: list[Edge] = []
    folders = files = 0
    truncated = False
    unreadable: list[str] = []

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
    queue = deque([(root, offset, "n0", 1, above)])
    while queue:
        folder, relative, node_id, depth, inherited = queue.popleft()
        try:
            rules = inherited + (_gitignore(folder, relative) if use_gitignore else [])
        except UnreadableRules:
            if folder == root:
                raise
            unreadable.append(
                relative[len(offset) :]
            )  # sem as regras, nada do que há dentro aparece
            continue
        try:
            children = _children(folder, stop)
        except OSError:
            if folder == root:
                raise DiagramError("Sem permissão para ler a pasta.") from None
            continue
        shown_files = hidden_files = 0
        for name, is_dir in children:
            _check(stop)
            path = relative + name
            if _builtin_ignored(name, is_dir):
                continue
            # As regras do Git partem da raiz do repositório; as do usuário, da pasta escolhida.
            if is_ignored(user_rules, path[len(offset) :], is_dir, is_ignored(rules, path, is_dir)):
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
    warnings = tuple(
        f"O .gitignore de {clean(path)} não pôde ser lido: o que há nessa pasta ficou de fora."
        for path in unreadable
    )
    return ScanResult(Graph(direction, nodes, edges), folders, files, truncated, warnings)
