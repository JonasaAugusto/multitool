"""Download de modelos: revisão fixa, retomada, checagem de espaço e SHA-256."""

from __future__ import annotations

import hashlib
import re
import shutil
import ssl
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

_CHUNK = 1024 * 1024
_DISK_MARGIN = 200 * 1024 * 1024


class ModelError(Exception):
    """Mensagem em português, segura para mostrar ao usuário."""


class DownloadCancelled(ModelError):
    """Interrompido a pedido do usuário; o que já foi baixado fica para a retomada."""


@dataclass(frozen=True)
class ModelFile:
    """Arquivo esperado. ``name`` é relativo à pasta do modelo e pode ter subpastas com "/"."""

    name: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        _check_name(self.name)


def _check_name(name: str) -> None:
    # Dois-pontos cobre "C:arquivo" e os fluxos alternativos do NTFS.
    if re.search(r'[\\:*?"<>|\x00-\x1f]', name) or any(
        part in ("", ".", "..") for part in name.split("/")
    ):
        raise ModelError(f"Nome de arquivo inválido: {name!r}.")


def huggingface_url(repository: str, revision: str, name: str) -> str:
    """Endereço de um arquivo numa revisão fixa: o que é baixado é o que foi testado."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ModelError("A revisão precisa ser o commit completo, com 40 dígitos hexadecimais.")
    if not re.fullmatch(r"\w[\w.-]*/\w[\w.-]*", repository, re.ASCII):
        raise ModelError(f"Repositório inválido: {repository!r}.")
    _check_name(name)
    return f"https://huggingface.co/{repository}/resolve/{revision}/{quote(name)}"


@dataclass
class Progress:
    """Estado compartilhado entre a thread do download e quem o acompanha."""

    done: int = 0
    total: int = 0
    stage: str = ""

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0


def total_size(files: tuple[ModelFile, ...]) -> int:
    return sum(f.size for f in files)


def is_complete(folder: Path, files: tuple[ModelFile, ...]) -> bool:
    """Confere presença e tamanho; o SHA-256 é verificado ao baixar."""
    try:
        return all((folder / f.name).stat().st_size == f.size for f in files)
    except OSError:
        return False


def downloaded_bytes(folder: Path, files: tuple[ModelFile, ...]) -> int:
    total = 0
    for file in files:
        if is_complete(folder, (file,)):
            total += file.size
            continue
        part = folder / f"{file.name}.part"
        if part.is_file() and (size := part.stat().st_size) <= file.size:
            total += size
    return total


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


def fetch(
    folder: Path,
    sources: list[tuple[str, ModelFile]],
    progress: Progress,
    cancel: threading.Event,
) -> Path:
    """Baixa cada (endereço, arquivo esperado) para a pasta, com retomada e SHA-256.

    Bloqueia: rode fora da thread da interface.
    """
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
                target.parent.mkdir(parents=True, exist_ok=True)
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
        # Sem compressão: a retomada conta os bytes do arquivo original.
        headers = {"Accept-Encoding": "identity"}
        if have:
            headers["Range"] = f"bytes={have}-"
        progress.stage = f"Baixando {file.name}…"
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code not in (200, 206):
                raise ModelError(f"O servidor respondeu HTTP {response.status_code}.")
            if have and response.status_code == 200:  # servidor ignorou o Range
                have = 0
                digest = hashlib.sha256()
            with part.open("ab" if have else "wb") as stream:
                # Sem tamanho fixo de bloco: em rede lenta, o cancelamento não espera acumular 1 MB.
                for block in response.iter_bytes():
                    _check(cancel)
                    have += len(block)
                    if have > file.size:
                        break
                    stream.write(block)
                    digest.update(block)
                    progress.done = base + have
    if have < file.size:
        raise ModelError("O download terminou incompleto. Tente de novo para continuar.")
    if have > file.size or digest.hexdigest() != file.sha256.lower():
        part.unlink(missing_ok=True)
        raise ModelError(f"{file.name} chegou corrompido (verificação SHA-256). Baixe novamente.")
    part.replace(target)


def _check(cancel: threading.Event) -> None:
    if cancel.is_set():
        raise DownloadCancelled("Download interrompido.")
