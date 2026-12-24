"""Diagrama de arquitetura a partir dos nomes de uma pasta, com a resposta conferida. Sem Qt.

Só saem nomes relativos à pasta escolhida; o nome dela, o caminho no computador e o conteúdo dos
arquivos, nunca. ``scan`` já tira os segredos, o que é ignorado pelo Git e os atalhos.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from featherbox_kit.outgoing import Outgoing, protect
from featherbox_kit.prompts import Isolation

from . import logic
from .logic import DiagramError, Request, amount
from .scan import ScanResult, scan

MAX_NAMES = 500
FILES_PER_FOLDER = 40
# Além dos que ``scan`` já esconde: aqui o nome sairia do computador.
_SECRET_NAMES = (
    ".envrc",
    "*.env.*",
    ".netrc",
    "_netrc",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".git-credentials",
    ".htpasswd",
    "id_dsa*",
    "id_ecdsa*",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.asc",
    "*.gpg",
    "*.age",
    "*credentials*",
    "*service-account*.json",
    "*service_account*.json",
    "secrets.*",
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
)


# -- lista de nomes ------------------------------------------------------------
@dataclass(frozen=True)
class Listing:
    """Os nomes que podem ser enviados, do nível de cima para o de baixo; pasta termina em "/"."""

    names: tuple[str, ...]
    left_out: int = 0  # não couberam; os que o usuário tirou não entram na conta
    warnings: tuple[str, ...] = ()


def read(folder: Path, *, depth: int = 3, files: bool = True, extra: str = "") -> ScanResult:
    """Lê os nomes para este fim: o .gitignore vale sempre e a leitura tem limite."""
    return scan(
        folder,
        max_depth=depth,
        include_files=files,
        files_per_folder=FILES_PER_FOLDER,
        max_nodes=MAX_NAMES,
        extra=extra,
    )


def _is_secret(path: str) -> bool:
    return any(
        fnmatchcase(part, pattern)
        for part in path.lower().rstrip("/").split("/")
        for pattern in _SECRET_NAMES
    )


def _key(name: str) -> str:
    return name.strip().replace("\\", "/").removeprefix("./").strip("/").casefold()


def _within(path: str, folders: Collection[str]) -> bool:
    """Se o caminho é um destes ou está dentro de um deles; todos já no formato de ``_key``."""
    parts = path.split("/")
    return any("/".join(parts[:size]) in folders for size in range(1, len(parts) + 1))


def listing(result: ScanResult, excluded: Collection[str] = ()) -> Listing:
    """Nomes a enviar. Tirar uma pasta tira o que há dentro; um nome desconhecido é erro.

    É erro para que uma letra trocada não envie o que se queria esconder.
    """
    parent = {edge.target: edge.source for edge in result.graph.edges}
    paths: dict[str, str] = {}
    names: list[str] = []
    hidden: list[tuple[str, int]] = []  # pasta e quantos arquivos dela não foram listados
    for node in result.graph.nodes:
        if node.id not in parent:
            paths[node.id] = ""  # a raiz: o nome dela não sai
            continue
        base = paths[parent[node.id]]
        if node.kind == "more":
            hidden.append((base, int(node.label[1:].split()[0])))
            continue
        end = "/" if node.kind == "folder" else ""
        paths[node.id] = base + logic.clean(node.label.removesuffix(end)) + end
        names.append(paths[node.id])

    unwanted = {_key(name) for name in excluded}
    if unwanted - {_key(name) for name in names}:
        raise DiagramError(
            "Um dos nomes a tirar não está na lista. Confira como ele aparece na prévia."
        )
    wanted = [name for name in names if not _within(_key(name), unwanted)]
    safe = [name for name in wanted if not _is_secret(name)]
    ordered = sorted(safe, key=lambda name: name.rstrip("/").count("/"))
    unlisted = sum(
        count
        for base, count in hidden
        if not (base and (_within(_key(base), unwanted) or _is_secret(base)))
    )
    left_out = max(0, len(ordered) - MAX_NAMES) + unlisted

    warnings = []
    if len(safe) < len(wanted):
        count = amount(len(wanted) - len(safe), "nome parecia", "nomes pareciam")
        warnings.append(f"{count} de chave ou senha, fora do envio.")
    if left_out:
        count = amount(left_out, "nome ficou", "nomes ficaram")
        warnings.append(f"{count} de fora do envio por causa do limite.")
    if result.truncated:
        warnings.append(
            f"A leitura parou em {MAX_NAMES} itens. Há mais na pasta, que não foram contados; "
            "diminua a profundidade ou ignore o que não interessa."
        )
    return Listing(tuple(ordered[:MAX_NAMES]), left_out, tuple(warnings))


# -- pedido --------------------------------------------------------------------
@dataclass(frozen=True)
class NamesRequest(Request):
    names: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()  # avisos da lista, repetidos no resultado


def _protect(names: tuple[str, ...], personal: bool) -> tuple[str, tuple[Outgoing, ...]]:
    """Lista em JSON, um nome por linha: nem quebra de linha nem aspas fingem ser outro nome."""

    def as_json(items: Iterable[str]) -> str:
        return json.dumps(list(items), ensure_ascii=False, indent=0)

    whole = protect(as_json(names), personal=personal)
    try:
        if whole.restore_data(json.loads(whole.text)) == list(names):
            return whole.text, (whole,)
    except ValueError:
        pass
    # Um trecho mascarado passou de um nome para outro: protege cada um em separado.
    each = tuple(protect(name, personal=personal) for name in names)
    return as_json(item.text for item in each), each


def prepare(listing: Listing, *, personal: bool = True) -> NamesRequest:
    if not listing.names:
        raise DiagramError("Não há nenhum nome para enviar.")
    text, protected = _protect(listing.names, personal)
    isolation = Isolation()
    system = (
        "Você desenha diagramas de arquitetura de software. Recebe só os nomes das pastas e dos "
        "arquivos de um projeto, numa lista JSON; pasta termina em /. Deduza os componentes e as "
        "ligações prováveis e responda somente com um objeto JSON neste formato: "
        '{"direction": "TD" ou "LR", '
        '"nodes": [{"id": "api", "label": "API", "shape": "box" | "round" | "db" | "decision", '
        '"nomes": ["api/"]}], '
        '"edges": [{"from": "api", "to": "banco", "label": "SQL"}]}. '
        'Em "nomes", copie da lista, sem mudar nada, os nomes que o componente representa; uma '
        "pasta já inclui o que está dentro dela. Não invente nomes: deixe a lista vazia se o "
        f"componente for uma suposição. Use no máximo {logic.MAX_AI_NODES} nós e rótulos curtos "
        f"em português do Brasil. {logic.data_rule('nomes', isolation)} {logic.MARKER_RULE}"
    )
    messages = (
        {"role": "system", "content": system},
        {"role": "user", "content": isolation.wrap("nomes", text)},
    )
    return NamesRequest(messages, protected, listing.names, listing.warnings)
