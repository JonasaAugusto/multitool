"""Modelo Whisper large-v3: localização, verificação e download sob demanda (sem Qt)."""

from __future__ import annotations

import hashlib
import os
import shutil
import ssl
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = "Systran/faster-whisper-large-v3"  # conversão CTranslate2, licença MIT
# Revisão e hashes fixos: o que é baixado é exatamente o que foi testado.
REVISION = "edaa852ec7e145841d8ffdb056a99866b5f0a478"
BASE_URL = "https://huggingface.co"
FOLDER = "large-v3"
_CHUNK = 1024 * 1024
_DISK_MARGIN = 200 * 1024 * 1024


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str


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


class ModelError(Exception):
    pass


class DownloadCancelled(ModelError):
    pass


@dataclass
class Progress:
    """Estado compartilhado entre a thread do download e quem o acompanha."""

    done: int = 0
    total: int = 0
    stage: str = ""

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0


def total_size(files: tuple[ModelFile, ...] = FILES) -> int:
    return sum(f.size for f in files)


def is_complete(folder: Path, files: tuple[ModelFile, ...] = FILES) -> bool:
    """Confere presença e tamanho; o SHA-256 é verificado ao baixar."""
    try:
        return all((folder / f.name).stat().st_size == f.size for f in files)
    except OSError:
        return False


def downloaded_bytes(folder: Path, files: tuple[ModelFile, ...] = FILES) -> int:
    total = 0
    for file in files:
        for path in (folder / file.name, folder / f"{file.name}.part"):
            if path.is_file():
                total += min(path.stat().st_size, file.size)
                break
    return total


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
    if is_complete(own):
        return own, "app"
    cached = huggingface_snapshot(env)
    if is_complete(cached):
        return cached, "cache"
    return None


def remove(models_dir: Path) -> None:
    """Apaga só a cópia do app; o cache do Hugging Face não é tocado."""
    shutil.rmtree(models_dir / FOLDER, ignore_errors=True)


def format_bytes(value: float) -> str:
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.2f} GB".replace(".", ",")


def check_space(folder: Path, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    if free < needed + _DISK_MARGIN:
        raise ModelError(
            f"Espaço insuficiente: são necessários {format_bytes(needed + _DISK_MARGIN)} "
            f"e há {format_bytes(free)} livres."
        )


def download(
    folder: Path,
    progress: Progress,
    cancel: threading.Event,
    *,
    files: tuple[ModelFile, ...] = FILES,
    base_url: str = BASE_URL,
) -> Path:
    """Baixa o modelo (retomando arquivos parciais) e confere o SHA-256 de cada arquivo.

    Bloqueia: rode fora da thread da interface.
    """
    sources = [(f"{base_url}/{REPOSITORY}/resolve/{REVISION}/{f.name}", f) for f in files]
    return fetch(folder, sources, progress, cancel)


def fetch(
    folder: Path,
    sources: list[tuple[str, ModelFile]],
    progress: Progress,
    cancel: threading.Event,
) -> Path:
    """Baixa cada (endereço, arquivo esperado) para a pasta, com retomada e SHA-256."""
    import httpx

    folder.mkdir(parents=True, exist_ok=True)
    files = tuple(file for _, file in sources)
    progress.total = total_size(files)
    progress.done = downloaded_bytes(folder, files)
    check_space(folder, progress.total - progress.done)
    timeout = httpx.Timeout(60.0, connect=30.0)
    # Repositório de certificados do Windows: funciona também onde um antivírus ou proxy
    # inspeciona HTTPS. A verificação continua obrigatória.
    trust = ssl.create_default_context()
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, verify=trust) as client:
            finished = 0
            for url, file in sources:
                target = folder / file.name
                if not (target.is_file() and target.stat().st_size == file.size):
                    _download_file(client, url, target, file, finished, progress, cancel)
                finished += file.size
                progress.done = finished
    except httpx.HTTPError as error:
        raise ModelError(
            f"Falha na conexão ({type(error).__name__}). Tente de novo: o download continua "
            "de onde parou."
        ) from error
    except OSError as error:
        raise ModelError(f"Não foi possível gravar o arquivo: {error.strerror or error}") from error
    return folder


def _download_file(client, url, target: Path, file: ModelFile, base: int, progress, cancel):
    part = target.with_name(f"{target.name}.part")
    digest = hashlib.sha256()
    have = part.stat().st_size if part.is_file() else 0
    if have > file.size:
        part.unlink()
        have = 0
    if have:
        progress.stage = f"Conferindo a parte já baixada de {file.name}…"
        with part.open("rb") as stream:
            while block := stream.read(_CHUNK):
                _check(cancel)
                digest.update(block)
    if have < file.size:
        headers = {"Range": f"bytes={have}-"} if have else {}
        progress.stage = f"Baixando {file.name}…"
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code not in (200, 206):
                raise ModelError(f"O servidor respondeu HTTP {response.status_code}.")
            if have and response.status_code == 200:  # servidor ignorou o Range
                have = 0
                digest = hashlib.sha256()
            with part.open("ab" if have else "wb") as stream:
                for block in response.iter_bytes(_CHUNK):
                    _check(cancel)
                    have += len(block)
                    if have > file.size:
                        break
                    stream.write(block)
                    digest.update(block)
                    progress.done = base + have
    if have < file.size:
        raise ModelError("O download terminou incompleto. Tente de novo para continuar.")
    if have > file.size or digest.hexdigest() != file.sha256:
        part.unlink(missing_ok=True)
        raise ModelError(f"{file.name} chegou corrompido (verificação SHA-256). Baixe novamente.")
    part.replace(target)


def _check(cancel: threading.Event) -> None:
    if cancel.is_set():
        raise DownloadCancelled("Download interrompido.")
