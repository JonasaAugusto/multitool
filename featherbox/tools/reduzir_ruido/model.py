"""Modelo DPDFNet de 48 kHz: localização, download sob demanda e conferência (sem Qt)."""

from __future__ import annotations

import hashlib
import shutil
import threading
from pathlib import Path

from featherbox_kit.download import (
    ModelError,
    ModelFile,
    Progress,
    fetch,
    huggingface_url,
    is_complete,
)

REPOSITORY = "Ceva-IP/DPDFNet"  # conta do próprio autor
# Revisão e hash fixos: o que é baixado e carregado é exatamente o que foi testado.
REVISION = "dd6818d00f50c836fed43a6243ebe49116de5964"
FOLDER = "dpdfnet2_48khz_hr"
FILE = ModelFile(
    "onnx/dpdfnet2_48khz_hr.onnx",
    10_493_337,
    "7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b",
)
LICENSE_NOTE = "Modelo DPDFNet, da Ceva, sob a licença Apache-2.0 (huggingface.co/Ceva-IP/DPDFNet)."


def locate(models_dir: Path) -> Path | None:
    """Arquivo ONNX já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``verify``."""
    folder = models_dir / FOLDER
    return folder / FILE.name if is_complete(folder, (FILE,)) else None


def verify(path: Path) -> None:
    """Confere o SHA-256. Levanta ModelError se o arquivo não for exatamente o esperado."""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ModelError("O modelo de redução de ruído não foi encontrado. Baixe-o.") from error
    if digest != FILE.sha256:
        raise ModelError(
            "O modelo de redução de ruído está corrompido ou foi alterado. Baixe-o de novo."
        )


def download(models_dir: Path, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o modelo, com retomada e SHA-256, e devolve o arquivo ONNX.

    Bloqueia: rode fora da thread da interface.
    """
    existing = locate(models_dir)
    if existing is not None:
        # fetch pula o arquivo de tamanho certo: sem isto, um modelo corrompido nunca seria trocado.
        try:
            verify(existing)
        except ModelError:
            existing.unlink(missing_ok=True)
    source = (huggingface_url(REPOSITORY, REVISION, FILE.name), FILE)
    return fetch(models_dir / FOLDER, [source], progress, cancel) / FILE.name


def remove(models_dir: Path) -> None:
    """Apaga só a pasta deste modelo."""
    shutil.rmtree(models_dir / FOLDER, ignore_errors=True)
