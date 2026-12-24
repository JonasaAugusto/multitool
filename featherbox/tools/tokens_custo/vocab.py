"""Vocabulários públicos usados na contagem: revisão fixa, SHA-256 e download só a pedido."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit.download import ModelFile, Progress, fetch, huggingface_url, is_complete


@dataclass(frozen=True)
class Vocabulary:
    id: str
    label: str
    license: str
    source: str  # página da revisão fixa, para o usuário conferir
    file: ModelFile
    url: str


def _vocabulary(
    id: str, label: str, license: str, repository: str, revision: str, size: int, sha256: str
) -> Vocabulary:
    file = ModelFile("tokenizer.json", size, sha256)
    return Vocabulary(
        id,
        label,
        license,
        f"https://huggingface.co/{repository}/tree/{revision}",
        file,
        huggingface_url(repository, revision, file.name),
    )


VOCABULARIES: dict[str, Vocabulary] = {
    v.id: v
    for v in (
        _vocabulary(
            "deepseek",
            "DeepSeek V4",
            "MIT",
            "deepseek-ai/DeepSeek-V4.1-Flash-1214",
            "1589ebaad349c28fa53ee02584ff0b48c1728522",
            6367257,
            "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b",
        ),
        _vocabulary(
            "o200k",
            "o200k_base, da OpenAI",
            "MIT",
            "Xenova/gpt-4o",
            "7956d98f2a83b2751a98ea7136fdf7fe6cf54e69",
            9729051,
            "43a3ad4618a6a938f8c2614154ea10c31ad53a62d5683ae0b0e6133575cef07e",
        ),
    )
}


def vocabulary_path(models_dir: Path, vocabulary_id: str) -> Path:
    return models_dir / vocabulary_id / VOCABULARIES[vocabulary_id].file.name


def is_ready(models_dir: Path, vocabulary_id: str) -> bool:
    """Confere presença e tamanho; o SHA-256 é conferido ao baixar e ao carregar."""
    return is_complete(models_dir / vocabulary_id, (VOCABULARIES[vocabulary_id].file,))


def is_intact(path: Path, vocabulary_id: str) -> bool:
    """Arquivo trocado, mesmo com o tamanho certo, daria uma contagem errada chamada de exata."""
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return digest == VOCABULARIES[vocabulary_id].file.sha256


def download(
    models_dir: Path, vocabulary_id: str, progress: Progress, cancel: threading.Event
) -> Path:
    """Baixa um vocabulário e devolve o arquivo. Bloqueia: rode fora da thread da interface."""
    vocabulary = VOCABULARIES[vocabulary_id]
    path = vocabulary_path(models_dir, vocabulary_id)
    # O kit pula o que já tem o tamanho certo; sem isto, um arquivo estragado nunca seria trocado.
    if is_ready(models_dir, vocabulary_id) and not is_intact(path, vocabulary_id):
        path.unlink()
    fetch(path.parent, [(vocabulary.url, vocabulary.file)], progress, cancel)
    return path
