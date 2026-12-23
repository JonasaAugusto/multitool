"""Bibliotecas CUDA da NVIDIA: componente opcional, proprietário, instalado só a pedido.

Não fazem parte do Featherbox (licença MIT) nem do executável distribuído. Sem elas a
transcrição funciona normalmente na CPU.
"""

from __future__ import annotations

import shutil
import threading
import zipfile
from pathlib import Path

from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    ModelFile,
    Progress,
    check_space,
    fetch,
)

PACKAGE = "nvidia-cublas-cu12"
VERSION = "12.9.2.10"
FOLDER = "cuda"
LICENSE_PAGE = f"https://pypi.org/project/{PACKAGE}/{VERSION}/"
# Pacote oficial publicado pela NVIDIA no PyPI, com hash fixo.
URL = (
    "https://files.pythonhosted.org/packages/20/e2/"
    "fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/"
    "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl"
)
WHEEL = ModelFile(
    "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl",
    553162896,
    "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661",
)
# Só o necessário para o CTranslate2.
LIBRARIES = ("cublas64_12.dll", "cublasLt64_12.dll")


def folder(models_dir: Path) -> Path:
    return models_dir / FOLDER


def is_installed(models_dir: Path) -> bool:
    return all((folder(models_dir) / name).is_file() for name in LIBRARIES)


def remove(models_dir: Path) -> None:
    shutil.rmtree(folder(models_dir), ignore_errors=True)


def install(
    destination: Path,
    progress: Progress,
    cancel: threading.Event,
    *,
    url: str = URL,
    wheel: ModelFile = WHEEL,
) -> Path:
    """Baixa o pacote, extrai as DLLs e a licença e apaga o pacote. Bloqueia."""
    fetch(destination, [(url, wheel)], progress, cancel)
    package = destination / wheel.name
    progress.stage = "Extraindo as bibliotecas…"
    try:
        with zipfile.ZipFile(package) as archive:
            wanted = {}
            for info in archive.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                # Só o nome final é usado: nada é gravado fora da pasta de destino.
                if name in LIBRARIES or name.lower().startswith("license"):
                    wanted[name] = info
            missing = [n for n in LIBRARIES if n not in wanted]
            if missing:
                raise ModelError(f"O pacote não contém {', '.join(missing)}.")
            check_space(destination, sum(i.file_size for i in wanted.values()))
            for name, info in wanted.items():
                partial = destination / f"{name}.part"
                with archive.open(info) as source, partial.open("wb") as target:
                    while block := source.read(1024 * 1024):
                        if cancel.is_set():
                            raise DownloadCancelled("Instalação interrompida.")
                        target.write(block)
                partial.replace(destination / name)
    except (zipfile.BadZipFile, OSError) as error:
        raise ModelError(f"Não foi possível extrair o pacote: {error}") from error
    finally:
        for leftover in destination.glob("*.dll.part"):
            leftover.unlink(missing_ok=True)
    package.unlink(missing_ok=True)
    return destination
