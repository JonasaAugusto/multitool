"""Contagem de tokens no próprio computador. Toda contagem diz se é exata ou estimativa."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import vocab

if TYPE_CHECKING:
    from tokenizers import Tokenizer

MAX_CHARS = 5_000_000
_BYTES_PER_TOKEN = 4
_PROVIDERS = ("deepseek", "openai", "anthropic", "google")
_EXACT = {
    "deepseek": {"deepseek-flash": "deepseek", "deepseek-v4-pro": "deepseek"},
    "openai": dict.fromkeys(("gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini"), "o200k"),
}
_PLAIN_TEXT = (
    "Vale para o texto puro: a chamada real soma alguns tokens de formatação das mensagens."
)
_NOT_PUBLISHED = (
    "o fabricante não publica o vocabulário deste modelo, e a contagem oficial exige enviar o texto"
)


class TokenError(ValueError):
    """Mensagem em português, pronta para mostrar ao usuário."""


@dataclass(frozen=True)
class Count:
    tokens: int
    exact: bool
    method: str
    explanation: str


def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar os vocabulários fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "tokens_custo"
    own = base / "tokens_custo" / "modelos"  # a mesma que StandaloneContext usa
    for folder in (app, own):
        if any(vocab.is_ready(folder, name) for name in vocab.VOCABULARIES):
            return folder
    return app if app.is_dir() else own


def _split(model: str) -> tuple[str, str]:
    """(provedor, nome). Sem o provedor, ele é deduzido do início do nome."""
    provider, slash, name = model.strip().partition("/")
    if slash:
        return provider, name
    prefixes = {"deepseek-": "deepseek", "gpt-": "openai", "claude-": "anthropic"}
    prefixes["gemini-"] = "google"
    found = next((p for start, p in prefixes.items() if provider.startswith(start)), "")
    return found, provider


def vocabulary_for(model: str) -> tuple[str, bool] | None:
    """(vocabulário, se a contagem é exata) ou None para modelo desconhecido."""
    provider, name = _split(model)
    if provider not in _PROVIDERS:
        return None
    if vocabulary := _EXACT.get(provider, {}).get(name):
        return vocabulary, True
    if provider == "openai" and name.startswith("gpt-5"):  # prefixo da tabela do tiktoken
        return "o200k", True
    starts = {"openai": "gpt-6", "anthropic": "claude-", "google": "gemini-"}
    if (start := starts.get(provider)) and name.startswith(start):
        return "o200k", False
    return None


_lock = threading.Lock()
_loaded: dict[str, tuple[tuple, Tokenizer]] = {}


def _load(models_dir: Path, vocabulary_id: str) -> Tokenizer:
    """Carrega uma vez e guarda. Cada um ocupa cerca de 40 MB, mas relê-lo prende o GIL por até
    0,8 s: a tela, que conta com os dois a cada mudança do texto, congelaria sempre."""
    path = vocab.vocabulary_path(models_dir, vocabulary_id)
    corrupted = TokenError(
        f"O vocabulário {vocab.VOCABULARIES[vocabulary_id].label} está corrompido. Baixe-o de novo."
    )
    with _lock:
        try:
            info = path.stat()
            key = (path, info.st_mtime_ns, info.st_size)
            if (kept := _loaded.get(vocabulary_id)) and kept[0] == key:
                return kept[1]
            intact = vocab.is_intact(path, vocabulary_id)
        except OSError as error:
            raise TokenError("Não foi possível ler o vocabulário baixado.") from error
        if not intact:
            raise corrupted
        from tokenizers import Tokenizer

        try:
            tokenizer = Tokenizer.from_file(str(path))
        except Exception as error:  # a biblioteca só levanta Exception
            raise corrupted from error
        # As APIs tratam "<|endoftext|>" escrito pelo usuário como texto comum.
        tokenizer.encode_special_tokens = True
        tokenizer.no_truncation()
        tokenizer.no_padding()
        _loaded[vocabulary_id] = key, tokenizer
        return tokenizer


def count(text: str, model: str, models_dir: Path | None) -> Count:
    """Conta sem usar a internet. Sem o vocabulário baixado, devolve uma estimativa grosseira."""
    return count_many(text, [model], models_dir)[model]


def count_many(text: str, models: Iterable[str], models_dir: Path | None) -> dict[str, Count]:
    """O mesmo para vários modelos, lendo o texto uma vez só por vocabulário."""
    if len(text) > MAX_CHARS:
        limit = f"{MAX_CHARS:,}".replace(",", ".")
        raise TokenError(f"Texto longo demais (limite de {limit} caracteres).")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:  # sem "from": a exceção original carrega o texto inteiro
        raise TokenError("O texto tem um caractere inválido e não pode ser contado.") from None

    totals: dict[str, int | None] = {}  # None: vocabulário que não foi baixado
    found = {}
    for model in models:
        known = vocabulary_for(model)
        if known and (name := known[0]) not in totals:
            ready = models_dir and vocab.vocabulary_path(models_dir, name).is_file()
            totals[name] = _tokens(text, models_dir, name) if ready else None
        found[model] = _describe(model, known, size, totals)
    return found


def _tokens(text: str, models_dir: Path, vocabulary_id: str) -> int:
    # Só as versões "batch" soltam o GIL: com encode(), um texto grande congelaria a tela, mesmo
    # contado em outra thread.
    tokenizer = _load(models_dir, vocabulary_id)
    return len(tokenizer.encode_batch_fast([text], add_special_tokens=False)[0])


def _describe(
    model: str, known: tuple[str, bool] | None, size: int, totals: dict[str, int | None]
) -> Count:
    if known is None:
        return _rough(size, "o modelo não é conhecido por esta ferramenta")
    vocabulary_id, exact = known
    label = vocab.VOCABULARIES[vocabulary_id].label
    tokens = totals[vocabulary_id]
    if tokens is None:
        reason = f"o vocabulário {label} não foi baixado"
        if not exact:
            reason += f"; mesmo com ele seria estimativa, porque {_inexact_reason(model)}"
        return _rough(size, reason)

    method = f"vocabulário {label}"
    if exact:
        return Count(
            tokens, True, method, f"Contagem exata com o vocabulário do modelo. {_PLAIN_TEXT}"
        )
    return Count(
        tokens,
        False,
        method,
        f"Estimativa com o vocabulário {label}: {_inexact_reason(model)}. {_PLAIN_TEXT}",
    )


def _inexact_reason(model: str) -> str:
    if _split(model)[0] == "openai":
        return "a tabela pública da OpenAI (tiktoken) ainda não cita este modelo"
    return _NOT_PUBLISHED


def _rough(size: int, reason: str) -> Count:
    return Count(
        -(-size // _BYTES_PER_TOKEN),
        False,
        f"bytes em UTF-8 divididos por {_BYTES_PER_TOKEN}",
        f"Estimativa grosseira pelo tamanho do texto: {reason}. {_PLAIN_TEXT}",
    )
