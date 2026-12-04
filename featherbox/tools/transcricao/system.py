"""Detecção do ambiente: ffmpeg, GPU NVIDIA, bibliotecas CUDA e espaço em disco (sem Qt)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
CUBLAS = "cublas64_12.dll"
# Memória livre aproximada que o large-v3 precisa na GPU, em MB.
VRAM_MINIMUM = 3600
VRAM_FULL = 6000


def find_program(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """Procura no PATH e no atalho do winget (o PATH do app pode ser anterior à instalação)."""
    env = os.environ if env is None else env
    # No Windows, which(nome) também olha a pasta atual: aqui só valem entradas absolutas do PATH.
    for folder in env.get("PATH", "").split(os.pathsep):
        if Path(folder).is_absolute() and (found := shutil.which(os.path.join(folder, name))):
            return found
    local = env.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
        if link.is_file():
            return str(link)
    return None


@dataclass(frozen=True)
class Gpu:
    name: str
    total_mb: int
    free_mb: int


def parse_gpu(output: str) -> Gpu | None:
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            return Gpu(parts[0], int(parts[1]), int(parts[2]))
    return None


def detect_gpu() -> Gpu | None:
    program = find_program("nvidia-smi")
    if not program:
        return None
    try:
        result = subprocess.run(
            [program, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_gpu(result.stdout) if result.returncode == 0 else None


def library_dirs(extra: Iterable[Path] = ()) -> list[Path]:
    """Pastas com DLLs CUDA: a instalada pelo app (extra) e pacotes nvidia-* do ambiente."""
    found = [Path(d) for d in extra if Path(d).is_dir()]
    # Sem importar nada: só vale se o usuário instalou o pacote por conta própria.
    spec = importlib.util.find_spec("nvidia")
    if spec and spec.submodule_search_locations:
        for root in spec.submodule_search_locations:
            found.extend(sorted(d for d in Path(root).glob("*/bin") if d.is_dir()))
    return found


def has_cuda_libraries(extra: Iterable[Path] = (), env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    path = (Path(p) for p in env.get("PATH", "").split(os.pathsep) if p)
    return any((folder / CUBLAS).is_file() for folder in (*library_dirs(extra), *path))


def register_cuda_libraries(extra: Iterable[Path] = ()) -> None:
    """Chamado no processo de transcrição, antes de carregar o CTranslate2."""
    folders = [str(d.resolve()) for d in library_dirs(extra)]
    if not folders:
        return
    os.environ["PATH"] = os.pathsep.join([*folders, os.environ.get("PATH", "")])
    if hasattr(os, "add_dll_directory"):
        for folder in folders:
            os.add_dll_directory(folder)


@dataclass(frozen=True)
class Device:
    device: str  # "cuda" | "cpu"
    compute_type: str
    note: str


class DeviceError(Exception):
    pass


def choose_device(preference: str, gpu: Gpu | None, cuda_libraries: bool) -> Device:
    """preference: "auto" | "cuda" | "cpu"."""
    cpu = Device("cpu", "int8", "CPU (bem mais lento)")
    if preference == "cpu":
        return cpu
    if gpu is None or not cuda_libraries:
        reason = (
            "sem GPU NVIDIA detectada"
            if gpu is None
            else "bibliotecas NVIDIA (opcionais) não instaladas"
        )
        if preference == "cuda":
            raise DeviceError(f"Não dá para usar a GPU: {reason}.")
        return Device("cpu", "int8", f"CPU (bem mais lento): {reason}")
    if preference == "auto" and gpu.free_mb < VRAM_MINIMUM:
        return Device(
            "cpu", "int8", f"CPU: só {gpu.free_mb} MB livres na GPU (precisa de {VRAM_MINIMUM})"
        )
    compute = "float16" if gpu.free_mb >= VRAM_FULL else "int8_float16"
    return Device("cuda", compute, f"{gpu.name} ({compute})")
