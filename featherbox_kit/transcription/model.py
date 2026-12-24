"""Modelo Whisper large-v3: localização, verificação e download sob demanda (sem Qt)."""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Mapping
from pathlib import Path

from featherbox_kit.download import ModelFile, Progress, fetch, huggingface_url, is_complete

REPOSITORY = "Systran/faster-whisper-large-v3"  # conversão CTranslate2, licença MIT
# Revisão e hashes fixos: o que é baixado é exatamente o que foi testado.
REVISION = "edaa852ec7e145841d8ffdb056a99866b5f0a478"
FOLDER = "large-v3"
OWNER = "transcricao"  # a ferramenta que baixou o modelo primeiro dá nome à pasta comum

FILES = (
    ModelFile(
        "config.json", 2394, "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9"
    ),
    ModelFile(
        "preprocessor_config.json",
        340,
        "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711",
    ),
    ModelFile(
        "tokenizer.json",
        2480617,
        "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca",
    ),
    ModelFile(
        "vocabulary.json",
        1068114,
        "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
    ),
    ModelFile(
        "model.bin",
        3087284237,
        "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1",
    ),
)


def huggingface_snapshot(env: Mapping[str, str] | None = None) -> Path:
    """Onde o modelo estaria no cache padrão do Hugging Face (somente leitura)."""
    env = os.environ if env is None else env
    if env.get("HF_HUB_CACHE"):
        hub = Path(env["HF_HUB_CACHE"])
    elif env.get("HF_HOME"):
        hub = Path(env["HF_HOME"]) / "hub"
    else:
        hub = Path.home() / ".cache" / "huggingface" / "hub"
    return hub / f"models--{REPOSITORY.replace('/', '--')}" / "snapshots" / REVISION


def locate(models_dir: Path, env: Mapping[str, str] | None = None) -> tuple[Path, str] | None:
    """(pasta, origem) do modelo utilizável. origem: "app" | "cache"."""
    own = models_dir / FOLDER
    if is_complete(own, FILES):
        return own, "app"
    cached = huggingface_snapshot(env)
    if is_complete(cached, FILES):
        return cached, "cache"
    return None


def shared_dir(models_dir: Path, env: Mapping[str, str] | None = None) -> Path:
    """Pasta do Whisper comum às ferramentas, para usar no lugar de ``models_dir``.

    Serve a ``locate``, ``download`` (com ``/ FOLDER``) e ``remove``, que apaga o modelo para
    todas. Só escolhe a pasta: não cria, não move e não baixa nada.
    """
    app = models_dir.parent / OWNER
    inside_app = app.is_dir() or models_dir.parent.name.casefold() == "models"
    candidates = [app, models_dir]
    if not inside_app:
        env = os.environ if env is None else env
        local = Path(env.get("LOCALAPPDATA") or "")
        if local.is_absolute():
            # A segunda é a da transcrição usada fora do app.
            candidates += [local / "Featherbox" / "models" / OWNER, local / OWNER / "modelos"]
    for folder in candidates:
        if is_complete(folder / FOLDER, FILES):
            return folder
    return app if inside_app else models_dir


def remove(models_dir: Path) -> None:
    """Apaga só a cópia em models_dir; o cache do Hugging Face não é tocado."""
    shutil.rmtree(models_dir / FOLDER, ignore_errors=True)


def download(
    folder: Path,
    progress: Progress,
    cancel: threading.Event,
    *,
    files: tuple[ModelFile, ...] = FILES,
) -> Path:
    """Baixa o modelo (retomando arquivos parciais) e confere o SHA-256 de cada arquivo.

    Bloqueia: rode fora da thread da interface.
    """
    sources = [(huggingface_url(REPOSITORY, REVISION, f.name), f) for f in files]
    return fetch(folder, sources, progress, cancel)
