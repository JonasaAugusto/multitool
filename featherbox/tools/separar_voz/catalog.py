"""Catálogo: o ÚNICO lugar que sabe qual é o modelo. Só o plano 10-08 preenche ``CHOSEN``.

A escolha é do usuário e ainda não foi feita. Nenhum outro módulo cita nome, endereço, tamanho ou
licença de modelo: trocar de modelo muda uma constante e a função de ``Model.load``.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit.download import (
    ModelError,
    ModelFile,
    Progress,
    fetch,
    huggingface_url,
    is_complete,
)

from .engine import Engine


@dataclass(frozen=True)
class Model:
    """Tudo o que muda de um modelo para outro, com o arquivo fixado por revisão e SHA-256."""

    id: str
    title: str
    folder: str  # subpasta própria dentro da pasta de modelos
    repository: str
    revision: str  # commit completo
    file: ModelFile  # nome, tamanho em bytes e SHA-256
    license_note: str
    data_note: str  # o que se sabe dos dados de treino
    quality_note: str
    memory_limit: int  # bytes, medido na máquina do usuário
    load: Callable[[Path], Engine]  # função de módulo, para passar ao outro processo

    def __post_init__(self) -> None:
        # ``remove`` apaga esta pasta inteira: ela nunca pode ser a própria pasta de modelos.
        if not re.fullmatch(r"\w[\w-]*", self.folder, re.ASCII):
            raise ValueError("a pasta do modelo precisa ser um nome simples")
        if not re.fullmatch(r"[0-9a-f]{64}", self.file.sha256) or self.file.size <= 0:
            raise ValueError("o arquivo do modelo precisa de tamanho e SHA-256")
        if not self.license_note.strip():
            raise ValueError("o modelo precisa declarar a licença")


CHOSEN: Model | None = None


def locate(model: Model, models_dir: Path) -> Path | None:
    """Arquivo já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``verify``."""
    folder = models_dir / model.folder
    return folder / model.file.name if is_complete(folder, (model.file,)) else None


def verify(model: Model, path: Path) -> None:
    """Confere o SHA-256. Levanta ModelError se o arquivo não for exatamente o esperado."""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ModelError("O modelo de separação de voz não foi encontrado. Baixe-o.") from error
    if digest != model.file.sha256:
        raise ModelError(
            "O modelo de separação de voz está corrompido ou foi alterado. Baixe-o de novo."
        )


def download(model: Model, models_dir: Path, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o modelo, com retomada e SHA-256, e devolve o arquivo.

    Bloqueia: rode fora da thread da interface, e só depois de um clique do usuário.
    """
    existing = locate(model, models_dir)
    if existing is not None:
        # fetch pula o arquivo de tamanho certo: sem isto, um modelo corrompido nunca seria trocado.
        try:
            verify(model, existing)
        except ModelError:
            existing.unlink(missing_ok=True)
    source = (huggingface_url(model.repository, model.revision, model.file.name), model.file)
    return fetch(models_dir / model.folder, [source], progress, cancel) / model.file.name


def remove(model: Model, models_dir: Path) -> None:
    """Apaga só a pasta deste modelo."""
    shutil.rmtree(models_dir / model.folder, ignore_errors=True)
