"""Modelos Real-ESRGAN: localização, download sob demanda e conferência (sem Qt)."""

from __future__ import annotations

import hashlib
import shutil
import threading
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

SCALE = 4  # as duas redes só fazem 4x


@dataclass(frozen=True)
class Model:
    """Uma rede. Revisão e hash são fixos: o que é baixado e carregado é o que foi testado."""

    folder: str
    repository: str
    revision: str
    file: ModelFile
    tile: int  # lado do bloco lido, em pixels, já com a sobreposição
    overlap: int  # medida: com menos que isto, a emenda aparece
    license_note: str


MODELS = {
    "rapido": Model(
        folder="realesr-general-x4v3",
        repository="Heliosoph/realesrgan-onnx",
        revision="488e5dda07333179f229a6205d92135eea4c25e9",
        file=ModelFile(
            "realesr-general-x4v3.onnx",
            4_871_181,
            "09b757accd747d7e423c1d352b3e8f23e77cc5742d04bae958d4eb8082b76fa4",
        ),
        tile=512,
        overlap=32,
        license_note=(
            "Modelo Real-ESRGAN (realesr-general-x4v3), de Xintao Wang, sob a licença "
            "BSD-3-Clause (github.com/xinntao/Real-ESRGAN). Conversão para ONNX feita por "
            "terceiro: huggingface.co/Heliosoph/realesrgan-onnx."
        ),
    ),
    "maximo": Model(
        folder="RealESRGAN_x4plus",
        repository="SceneWorks/real-esrgan-onnx",
        revision="09f741bac80a246b407da3ee902bf5f3291b602f",
        file=ModelFile(
            "real_esrgan_x4.onnx",
            67_051_616,
            "5c586662929cbc686c1a5c38d9c060dbdb4ea5863a1f7672b8c0761e6b89c033",
        ),
        tile=384,
        overlap=64,
        license_note=(
            "Modelo Real-ESRGAN (RealESRGAN_x4plus), de Xintao Wang, sob a licença "
            "BSD-3-Clause (github.com/xinntao/Real-ESRGAN). Conversão para ONNX feita por "
            "terceiro: huggingface.co/SceneWorks/real-esrgan-onnx."
        ),
    ),
}


def locate(models_dir: Path, quality: str) -> Path | None:
    """Arquivo ONNX já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``verify``."""
    chosen = MODELS[quality]
    folder = Path(models_dir) / chosen.folder
    return folder / chosen.file.name if is_complete(folder, (chosen.file,)) else None


def verify(path: Path, quality: str) -> None:
    """Confere o SHA-256. Levanta ModelError se o arquivo não for exatamente o esperado."""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ModelError("O modelo de ampliação não foi encontrado. Baixe-o.") from error
    if digest != MODELS[quality].file.sha256:
        raise ModelError("O modelo de ampliação está corrompido ou foi alterado. Baixe-o de novo.")


def download(models_dir: Path, quality: str, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o modelo, com retomada e SHA-256, e devolve o arquivo ONNX.

    Bloqueia: rode fora da thread da interface.
    """
    chosen = MODELS[quality]
    existing = locate(models_dir, quality)
    if existing is not None:
        # fetch pula o arquivo de tamanho certo: sem isto, um modelo corrompido nunca seria trocado.
        try:
            verify(existing, quality)
        except ModelError:
            existing.unlink(missing_ok=True)
    source = (huggingface_url(chosen.repository, chosen.revision, chosen.file.name), chosen.file)
    return fetch(Path(models_dir) / chosen.folder, [source], progress, cancel) / chosen.file.name


def remove(models_dir: Path, quality: str) -> None:
    """Apaga só a pasta deste modelo."""
    shutil.rmtree(Path(models_dir) / MODELS[quality].folder, ignore_errors=True)
