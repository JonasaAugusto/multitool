"""Separa o assunto do fundo com o U²-Net, neste computador e num processo separado, sem Qt.

Nenhuma imagem sai do computador: a única conexão é a de ``download``, que só roda a pedido.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit.download import ModelError, ModelFile, Progress, fetch, is_complete

_RELEASE = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
_LICENSE = (
    "Modelo {name}, de Xuebin Qin e outros, sob a licença Apache-2.0, segundo o autor "
    "(github.com/xuebinqin/U-2-Net/issues/208). Conversão para ONNX feita por terceiro: "
    "github.com/danielgatis/rembg."
)


@dataclass(frozen=True)
class Model:
    """Tamanho e hash são fixos: o que é baixado e carregado é o que foi testado."""

    id: str
    label: str
    file: ModelFile
    url: str
    license: str


MODELS = {
    "rapido": Model(
        "rapido",
        "Rápido",
        ModelFile(
            "u2netp.onnx",
            4_574_861,
            "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
        ),
        _RELEASE + "u2netp.onnx",
        _LICENSE.format(name="U²-Net-p"),
    ),
    "melhor": Model(
        "melhor",
        "Melhor",
        ModelFile(
            "u2net.onnx",
            175_997_641,
            "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491",
        ),
        _RELEASE + "u2net.onnx",
        _LICENSE.format(name="U²-Net"),
    ),
}


# -- modelos -----------------------------------------------------------------
def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar os modelos fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "image_batch"
    own = base / "image_batch" / "modelos"  # a mesma que StandaloneContext usa
    return app if any(locate(app, model) for model in MODELS.values()) else own


def locate(models_dir: Path, model: Model) -> Path | None:
    """Arquivo ONNX já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``verify``."""
    folder = Path(models_dir) / model.id
    return folder / model.file.name if is_complete(folder, (model.file,)) else None


def verify(path: Path, model: Model) -> None:
    """Confere o SHA-256. Levanta ModelError se o arquivo não for exatamente o esperado."""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ModelError("O modelo que separa o fundo não foi encontrado. Baixe-o.") from error
    if digest != model.file.sha256:
        raise ModelError("O modelo que separa o fundo está corrompido. Baixe-o de novo.")


def download(models_dir: Path, model: Model, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o modelo, com retomada e SHA-256, e devolve o arquivo ONNX.

    Bloqueia: rode fora da thread da interface, e só quando o usuário pedir.
    """
    existing = locate(models_dir, model)
    if existing is not None:
        # fetch pula o arquivo de tamanho certo: sem isto, um modelo corrompido nunca seria trocado.
        try:
            verify(existing, model)
        except ModelError:
            existing.unlink(missing_ok=True)
    folder = Path(models_dir) / model.id
    return fetch(folder, [(model.url, model.file)], progress, cancel) / model.file.name


def remove(models_dir: Path, model: Model) -> None:
    """Apaga só a pasta deste modelo."""
    shutil.rmtree(Path(models_dir) / model.id, ignore_errors=True)
