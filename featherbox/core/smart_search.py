"""Camada local da busca inteligente: ferramentas e snippets, sem custo e sem rede.

Sem o modelo, vale a busca textual. Com ele, os vetores são comparados no DuckDB (índice HNSW da
extensão vss quando disponível; sem ela, a mesma consulta percorre a tabela).

Privacidade: só os vetores das ferramentas (texto público dos manifestos) são gravados, na tabela
embeddings. Os snippets são cifrados em repouso, então os vetores deles existem apenas em memória.
Nada daqui executa comando algum.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from loguru import logger

from featherbox.core import search_model
from featherbox.core.crypto import Cipher
from featherbox.core.db import Database
from featherbox.core.manifest import ToolManifest
from featherbox.core.registry import ToolRegistry
from featherbox.core.search import (
    TextMatch,
    Words,
    content_terms,
    field_words,
    match,
    match_words,
    normalize,
    search_tools,
    tool_fields,
    wants_config,
)
from featherbox.core.tooldata import ToolData

# Convenção de onde a ferramenta Snippets guarda os registros (somente leitura).
SNIPPETS_TOOL = "snippets"
SNIPPETS_COLLECTION = "snippets"

# Limiares calibrados com o multilingual-e5-small, cujas similaridades ficam numa faixa estreita.
SIM_FLOOR = 0.845  # abaixo disso, o significado sozinho não gera sugestão
SIM_NEAR = 0.03  # distância máxima para o primeiro colocado
SNIPPET_NEAR = 0.02  # distância máxima de um snippet para a melhor ferramenta
SIM_CONFIDENT = 0.855
MARGIN_CONFIDENT = 0.02
IDLE_SECONDS = 180  # sem uso, o modelo sai da memória

_MAX_TOOLS = 8
_MAX_SNIPPETS = 6
_NEIGHBOURS = 40
_MIN_POINTS = 3
_CONTENT_CHARS = 4000  # do conteúdo de um snippet, o que entra na busca textual


@dataclass(frozen=True)
class SnippetHit:
    item_id: str
    title: str
    detail: str


@dataclass(frozen=True)
class Target:
    """Resultado em que a busca local confia o bastante para abrir sem perguntar."""

    tool_id: str
    params: dict[str, Any]
    label: str


@dataclass(frozen=True)
class Analysis:
    query: str
    tools: tuple[str, ...]
    snippets: tuple[SnippetHit, ...]
    target: Target | None
    wants_config: bool
    semantic: bool  # o modelo local participou
    warning: str = ""


@dataclass(frozen=True)
class _Snippet:
    item_id: str
    title: str
    description: str
    tags: str
    content: str

    @cached_property
    def words(self) -> Words:
        return field_words(
            (
                (self.title, 10),
                (self.tags, 6),
                (self.description, 2),
                (self.content[:_CONTENT_CHARS], 1),
            )
        )

    @property
    def passage(self) -> str:
        return f"passage: {self.title}. {self.description} {self.tags}\n{self.content[:600]}"

    @property
    def hit(self) -> SnippetHit:
        return SnippetHit(self.item_id, self.title, self.description)


def tool_passages(manifest: ToolManifest) -> list[str]:
    texts = [f"passage: {manifest.name}. {manifest.description}"]
    if manifest.keywords:
        texts.append("passage: " + ", ".join(manifest.keywords))
    return texts


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class SmartSearch:
    def __init__(
        self,
        db: Database,
        cipher: Cipher,
        registry: ToolRegistry,
        models_dir: Path,
        *,
        spec: search_model.ModelSpec = search_model.E5_SMALL,
        encoder_factory: Callable[[Path], Any] | None = None,
    ) -> None:
        self._db = db
        self._registry = registry
        self._snippet_data = ToolData(db, cipher, SNIPPETS_TOOL)
        self.spec = spec
        self.folder = Path(models_dir) / "busca"
        self._factory = encoder_factory
        self._encoder: Any = None
        self._lock = threading.RLock()  # modelo e tabelas temporárias
        self._timer: threading.Timer | None = None
        self._closed = False
        self._tables_signature: tuple | None = None
        self._snippet_vectors: dict[str, list[float]] = {}  # resumo do texto -> vetor
        self._snippet_cache: tuple[tuple, list[_Snippet]] | None = None
        self.progress = search_model.Progress()
        self._cancel: threading.Event | None = None

    # -- modelo -------------------------------------------------------------
    def missing_modules(self) -> list[str]:
        return [] if self._factory else search_model.missing_modules()

    @property
    def model_installed(self) -> bool:
        return search_model.is_installed(self.folder, self.spec)

    @property
    def semantic_ready(self) -> bool:
        return self.model_installed and not self.missing_modules()

    @property
    def loaded(self) -> bool:
        return self._encoder is not None

    @property
    def downloading(self) -> bool:
        return self._cancel is not None

    def download(self) -> None:
        """Bloqueia (rode em thread). Chame apenas por clique do usuário."""
        if self._cancel is not None:
            raise search_model.ModelError("O download já está em andamento.")
        self._cancel = cancel = threading.Event()
        try:
            search_model.download(self.folder, self.spec, self.progress, cancel)
        finally:
            self._cancel = None

    def cancel_download(self) -> None:
        if self._cancel is not None:
            self._cancel.set()

    def remove_model(self) -> None:
        with self._lock:
            self.release()
            search_model.remove(self.folder, self.spec)
            self._db.execute("DELETE FROM embeddings")

    def release(self) -> None:
        """Tira o modelo e os vetores da memória."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._encoder = None
            self._snippet_vectors.clear()
            self._snippet_cache = None
            if self._tables_signature is not None and not self._closed:
                self._db.execute("DROP TABLE IF EXISTS busca_ferramentas")
                self._db.execute("DROP TABLE IF EXISTS busca_snippets")
            self._tables_signature = None

    def close(self) -> None:
        """Encerramento do app: não espera uma codificação em andamento."""
        self._closed = True
        self.cancel_download()
        if self._timer is not None:
            self._timer.cancel()

    # -- snippets -----------------------------------------------------------
    def _snippets(self) -> list[_Snippet]:
        if SNIPPETS_TOOL not in self._registry.manifests:
            return []
        version = tuple(
            self._db.execute(
                "SELECT count(*), max(updated_at) FROM tool_data WHERE tool_id=? AND collection=?",
                [SNIPPETS_TOOL, SNIPPETS_COLLECTION],
            )[0]
        )
        if self._snippet_cache and self._snippet_cache[0] == version:
            return self._snippet_cache[1]
        found = []
        for item_id, value in self._snippet_data.items(SNIPPETS_COLLECTION):
            if not isinstance(value, dict):
                continue
            title, content = value.get("title"), value.get("content")
            if not isinstance(title, str) or not isinstance(content, str) or not title.strip():
                continue
            description = value.get("description")
            tags = value.get("tags")
            found.append(
                _Snippet(
                    item_id,
                    title,
                    description if isinstance(description, str) else "",
                    " ".join(t for t in tags if isinstance(t, str))
                    if isinstance(tags, list)
                    else "",
                    content,
                )
            )
        self._snippet_cache = (version, found)
        return found

    # -- vetores ------------------------------------------------------------
    def index(self) -> None:
        """Atualiza o índice (carrega o modelo se preciso). Bloqueia: rode em thread."""
        with self._lock:
            self._ensure_encoder()
            self._sync(self._snippets())
            self._arm_timer()

    def _ensure_encoder(self) -> None:
        if self._closed:
            raise RuntimeError("Busca encerrada")
        if self._encoder is None:
            factory = self._factory or search_model.Encoder
            self._encoder = factory(self.folder)

    def _arm_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE_SECONDS, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self) -> None:
        try:
            if not self._closed:
                self.release()
        except Exception:
            logger.exception("Falha ao liberar o modelo de busca")

    def _sync(self, snippets: list[_Snippet]) -> None:
        wanted: dict[tuple[str, str], str] = {}
        for manifest in self._registry.manifests.values():
            for number, text in enumerate(tool_passages(manifest)):
                wanted[(manifest.id, f"{number}:{_digest(text)}")] = text
        passages = {_digest(s.passage): s.passage for s in snippets}
        signature = (
            tuple(sorted(wanted)),
            tuple((s.item_id, _digest(s.passage)) for s in snippets),
        )
        if signature == self._tables_signature:
            return

        model = self.spec.id
        stored = set(
            self._db.execute("SELECT owner, item_id FROM embeddings WHERE model=?", [model])
        )
        missing = [key for key in wanted if key not in stored]
        vectors = self._encoder.encode([wanted[key] for key in missing]) if missing else []
        new_snippets = [d for d in passages if d not in self._snippet_vectors]
        if new_snippets:
            computed = self._encoder.encode([passages[d] for d in new_snippets])
            self._snippet_vectors.update(zip(new_snippets, computed, strict=True))
        for digest in [d for d in self._snippet_vectors if d not in passages]:
            del self._snippet_vectors[digest]

        with self._db.transaction():
            self._db.execute("DELETE FROM embeddings WHERE model<>?", [model])
            for owner, item_id in stored - set(wanted):
                self._db.execute(
                    "DELETE FROM embeddings WHERE owner=? AND item_id=? AND model=?",
                    [owner, item_id, model],
                )
            for (owner, item_id), vector in zip(missing, vectors, strict=True):
                self._db.execute(
                    "INSERT INTO embeddings VALUES (?, ?, ?, ?)", [owner, item_id, model, vector]
                )

        size = int(self.spec.dimensions)
        tool_rows = self._db.execute("SELECT owner, vector FROM embeddings WHERE model=?", [model])
        snippet_rows = [(s.item_id, self._snippet_vectors[_digest(s.passage)]) for s in snippets]
        use_index = self._db.load_vss()
        for table, rows in (("busca_ferramentas", tool_rows), ("busca_snippets", snippet_rows)):
            self._db.execute(
                f"CREATE OR REPLACE TEMP TABLE {table} (chave VARCHAR, vetor FLOAT[{size}])"
            )
            for key, vector in rows:
                self._db.execute(
                    f"INSERT INTO {table} VALUES (?, ?::FLOAT[{size}])", [key, list(vector)]
                )
            if use_index and rows:
                try:
                    self._db.execute(
                        f"CREATE INDEX {table}_hnsw ON {table} USING HNSW (vetor) "
                        "WITH (metric='cosine')"
                    )
                except Exception as error:  # sem índice, a consulta continua correta
                    logger.warning("Índice vss não criado: {}", type(error).__name__)
        self._tables_signature = signature

    def _nearest(self, table: str, vector: list[float]) -> dict[str, float]:
        size = int(self.spec.dimensions)
        rows = self._db.execute(
            f"SELECT chave, 1 - array_cosine_distance(vetor, ?::FLOAT[{size}]) FROM {table} "
            f"ORDER BY array_cosine_distance(vetor, ?::FLOAT[{size}]) LIMIT {_NEIGHBOURS}",
            [vector, vector],
        )
        best: dict[str, float] = {}
        for key, similarity in rows:
            best[key] = max(similarity, best.get(key, -1.0))
        return best

    def similarities(
        self, query: str, snippets: list[_Snippet]
    ) -> tuple[dict[str, float], dict[str, float]]:
        with self._lock:
            self._ensure_encoder()
            self._sync(snippets)
            vector = self._encoder.encode([f"query: {query}"])[0]
            result = (
                self._nearest("busca_ferramentas", vector),
                self._nearest("busca_snippets", vector),
            )
            self._arm_timer()
        return result

    # -- análise ------------------------------------------------------------
    def analyze(self, query: str, semantic: bool = False) -> Analysis:
        """semantic=True pode carregar o modelo e bloquear: rode em thread."""
        query = query.strip()
        manifests = self._registry.manifests
        snippets = self._snippets()
        tool_text = {i: match(tool_fields(m), query) for i, m in manifests.items()}
        terms = content_terms(query)
        snippet_text = {s.item_id: match_words(s.words, terms) for s in snippets}
        strict = [m.id for m in search_tools(manifests.values(), query)]
        tool_sims: dict[str, float] = {}
        snippet_sims: dict[str, float] = {}
        warning = ""
        used = False
        if semantic and query and self.semantic_ready:
            try:
                tool_sims, snippet_sims = self.similarities(query, snippets)
                used = True
            except Exception as error:
                # Sem log do conteúdo; a busca textual continua funcionando.
                logger.warning("Modelo de busca indisponível: {}", type(error).__name__)
                warning = (
                    "O modelo local não pôde ser usado; mostrando a busca textual. "
                    "Se persistir, remova e baixe o modelo novamente."
                )

        best_tool = max(tool_sims.values(), default=0.0)
        best_snippet = max(snippet_sims.values(), default=0.0)
        tool_floor = max(SIM_FLOOR, best_tool - SIM_NEAR)
        # Um snippet só entra pelo significado se chegar perto da melhor opção de todas.
        snippet_floor = max(SIM_FLOOR, best_tool - SNIPPET_NEAR, best_snippet - SIM_NEAR)
        tools = self._order(list(manifests), tool_text, tool_sims, strict, tool_floor)
        tools = tools[:_MAX_TOOLS]
        by_id = {s.item_id: s for s in snippets}
        found = self._order(list(by_id), snippet_text, snippet_sims, [], snippet_floor)
        found = found[:_MAX_SNIPPETS]
        target = (
            self._confident(
                query, tools, tool_text, tool_sims, snippets, snippet_text, snippet_sims
            )
            if query
            else None
        )
        return Analysis(
            query,
            tuple(tools),
            tuple(by_id[i].hit for i in found),
            target,
            wants_config(query),
            used,
            warning,
        )

    @staticmethod
    def _order(
        keys: list[str],
        text: dict[str, TextMatch],
        sims: dict[str, float],
        strict: list[str],
        floor: float,
    ) -> list[str]:
        chosen = [
            k
            for k in keys
            if k in strict
            # Só a descrição (peso baixo) não basta para sugerir.
            or (text[k].coverage >= 0.5 and text[k].points >= _MIN_POINTS)
            or sims.get(k, 0.0) >= floor
        ]

        def value(key: str) -> tuple:
            found = text[key]
            words = found.coverage * (1.0 if found.strong else 0.6)
            position = strict.index(key) if key in strict else len(strict)
            if sims:
                return (-(sims.get(key, 0.0) + 0.05 * words), position)
            # Sem modelo: o filtro estrito mantém a ordem de sempre.
            return (position, -found.coverage, -found.points)

        return sorted(chosen, key=value)

    def _confident(
        self,
        query: str,
        tools: list[str],
        tool_text: dict[str, TextMatch],
        tool_sims: dict[str, float],
        snippets: list[_Snippet],
        snippet_text: dict[str, TextMatch],
        snippet_sims: dict[str, float],
    ) -> Target | None:
        manifests = self._registry.manifests
        plain = normalize(query)

        def tool(tool_id: str) -> Target:
            return Target(tool_id, {}, manifests[tool_id].name)

        def snippet(item: _Snippet) -> Target:
            return Target(SNIPPETS_TOOL, {"busca": item.title}, f"snippet “{item.title}”")

        for tool_id, manifest in manifests.items():
            if normalize(manifest.name) == plain:
                return tool(tool_id)
        for item in snippets:
            if normalize(item.title) == plain:
                return snippet(item)

        by_words = _clear_winner(tool_text)
        ranked = sorted(tool_sims.items(), key=lambda pair: -pair[1])
        by_meaning = None
        if ranked and ranked[0][1] >= SIM_CONFIDENT:
            if len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= MARGIN_CONFIDENT:
                by_meaning = ranked[0][0]
        if by_words:
            # O significado pode vetar um casamento de palavras que ele nem coloca entre os dois.
            if not ranked or by_words in [k for k, _ in ranked[:2]]:
                return tool(by_words)
            return None
        if by_meaning:
            rivals = [k for k, v in tool_text.items() if v.coverage == 1 and v.strong]
            if not rivals or by_meaning in rivals:
                return tool(by_meaning)
            return None

        # Snippets só vencem quando nenhuma ferramenta explica a frase inteira.
        if any(v.coverage == 1 for v in tool_text.values()):
            return None
        by_id = {s.item_id: s for s in snippets}
        winner = _clear_winner(snippet_text)
        if winner:
            return snippet(by_id[winner])
        best = sorted(snippet_sims.items(), key=lambda pair: -pair[1])[:2]
        if best and best[0][1] >= SIM_CONFIDENT:
            rival = max([ranked[0][1] if ranked else 0.0, *(v for _, v in best[1:])])
            if best[0][1] - rival >= MARGIN_CONFIDENT:
                return snippet(by_id[best[0][0]])
        return None


def _clear_winner(matches: dict[str, TextMatch]) -> str | None:
    """Único candidato que explica todos os termos pelo nome ou pelas palavras-chave, com folga."""
    complete = sorted(((v.points, k) for k, v in matches.items() if v.coverage == 1), reverse=True)
    if not complete or not matches[complete[0][1]].strong:
        return None
    if len(complete) > 1 and complete[0][0] < 1.5 * complete[1][0]:
        return None
    return complete[0][1]
