"""Planejamento e execução das conversões, sem Qt.

Reuso fora do app: `run(Job((Path("foto.png"),), "pdf"), pasta_de_trabalho)`.
"""

from __future__ import annotations

import multiprocessing
import queue as queue_module
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from featherbox.tools.conversor import formats, media, worker
from featherbox.tools.conversor.formats import ConversionError
from featherbox.tools.conversor.media import Cancelled


@dataclass(frozen=True)
class Job:
    sources: tuple[Path, ...]
    target: str
    mode: str = "converter"  # "converter" | "compactar"
    quality: str = "media"
    max_side: int = 0  # 0 = manter a resolução
    merge: bool = True  # várias imagens para PDF: um arquivo só


@dataclass
class Outcome:
    path: Path
    name: str
    before: int
    after: int
    notes: list[str] = field(default_factory=list)


@dataclass
class Status:
    """Atualizado pela thread de trabalho; lido pela interface."""

    fraction: float = 0.0
    stage: str = ""


def merges(job: Job) -> bool:
    return (
        job.target == "pdf"
        and job.merge
        and len(job.sources) > 1
        and all(formats.category_of(formats.extension(s)) == formats.IMAGE for s in job.sources)
    )


def needs_ffmpeg(job: Job) -> bool:
    return any(
        formats.engine_for(formats.extension(s), job.target) == "ffmpeg"
        and not _is_copy(job, formats.extension(s))
        for s in job.sources
    )


def _is_copy(job: Job, ext: str) -> bool:
    return job.mode == "converter" and ext == job.target


def validate(job: Job) -> None:
    if not job.sources:
        raise ConversionError("Escolha ao menos um arquivo.")
    if job.mode not in formats.MODES or job.quality not in formats.QUALITIES:
        raise ConversionError("Modo ou qualidade inválidos.")
    if job.max_side and not 16 <= job.max_side <= 16000:
        raise ConversionError("Resolução máxima fora dos limites.")
    extensions = []
    for source in job.sources:
        if not source.is_file():
            raise ConversionError(f"{source.name}: o arquivo não existe.")
        if source.stat().st_size == 0:
            raise ConversionError(f"{source.name}: o arquivo está vazio.")
        ext = formats.extension(source)
        if not formats.category_of(ext):
            raise ConversionError(f"{source.name}: formato não suportado.")
        extensions.append(ext)
    if job.target not in formats.common_targets(extensions, job.mode):
        wanted = ", ".join(sorted({f".{e}" for e in extensions}))
        verb = "compactar" if job.mode == "compactar" else "converter"
        raise ConversionError(f"Não é possível {verb} {wanted} para .{job.target}.")


def run(
    job: Job,
    workdir: Path,
    *,
    cancel: threading.Event | None = None,
    status: Status | None = None,
    ffmpeg: str | None = None,
) -> Outcome:
    """Gera o resultado dentro de workdir. Bloqueia: chame fora da thread da interface."""
    validate(job)
    cancel = cancel or threading.Event()
    status = status or Status()
    if needs_ffmpeg(job):
        ffmpeg = ffmpeg or media.find_program("ffmpeg")
        if not ffmpeg:
            raise ConversionError(
                f"Áudio e vídeo precisam do ffmpeg. Instale com: {media.INSTALL_FFMPEG}"
            )
    before = sum(s.stat().st_size for s in job.sources)
    if merges(job) or (job.target == "zip" and len(job.sources) > 1):
        status.stage = "Gerando o arquivo único…"
        path = _python(job, job.sources, _folder(workdir, 0) / f"saida.{job.target}", cancel)
        stem = f"{job.sources[0].stem}-e-mais-{len(job.sources) - 1}"
        after = path.stat().st_size
        _check_gain(job, before, after)
        status.fraction = 1.0
        return Outcome(path, f"{stem}{path.suffix}", before, after)

    results: list[tuple[Path, str]] = []
    notes: list[str] = []
    count = len(job.sources)
    for index, source in enumerate(job.sources):
        if cancel.is_set():
            raise Cancelled("Conversão cancelada.")
        status.stage = f"{source.name} ({index + 1} de {count})" if count > 1 else source.name

        def progress(fraction: float, position: int = index) -> None:
            status.fraction = (position + fraction) / count

        progress(0.0)
        path, name = _one(job, source, _folder(workdir, index), cancel, progress, ffmpeg)
        if job.mode == "compactar":
            size, original = path.stat().st_size, source.stat().st_size
            if count == 1:
                _check_gain(job, original, size)
            elif size >= original:
                notes.append(f"{source.name} já estava compacto: mantido como era.")
                path, name = source, source.name
        results.append((path, name))
        progress(1.0)

    if count == 1:
        path, name = results[0]
        if path == job.sources[0]:  # quem recebe o resultado pode movê-lo: nunca o original
            path = Path(shutil.copy2(path, _folder(workdir, 0) / path.name))
        return Outcome(path, name, before, path.stat().st_size, notes)
    from featherbox.tools.conversor.compress import make_zip

    status.stage = "Reunindo os resultados num ZIP…"
    package = workdir / "lote.zip"
    make_zip(results, package)
    label = "compactados" if job.mode == "compactar" else "convertidos"
    return Outcome(package, f"{label}-{count}-arquivos.zip", before, package.stat().st_size, notes)


def _folder(workdir: Path, index: int) -> Path:
    folder = workdir / f"{index:04d}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _check_gain(job: Job, before: int, after: int) -> None:
    if job.mode == "compactar" and after >= before:
        raise ConversionError(
            f"Não houve ganho: o resultado teria {human(after)} e o original tem "
            f"{human(before)}. Tente uma qualidade menor ou outro formato."
        )


def _one(job: Job, source: Path, folder: Path, cancel, progress, ffmpeg) -> tuple[Path, str]:
    ext = formats.extension(source)
    if _is_copy(job, ext):
        return source, source.name
    # Nome fixo na pasta de trabalho: o do usuário só é aplicado no fim.
    destination = folder / f"saida.{job.target}"
    if formats.engine_for(ext, job.target) == "ffmpeg":
        media.run(
            ffmpeg, source, destination, job.target, job.quality, job.max_side, cancel, progress
        )
        path = destination
    else:
        path = _python(job, (source,), destination, cancel)
    suffix = "-compactado" if job.mode == "compactar" else ""
    return path, f"{source.stem}{suffix}{path.suffix}"


def _python(job: Job, sources, destination: Path, cancel: threading.Event) -> Path:
    task = {
        "sources": [str(s) for s in sources],
        "destination": str(destination),
        "target": job.target,
        "mode": job.mode,
        "quality": job.quality,
        "max_side": job.max_side,
    }
    return Path(run_process(worker.run, task, cancel))


def run_process(target: Callable[..., None], task: dict[str, Any], cancel: threading.Event) -> Any:
    """Executa target(fila, task) num processo novo e devolve o valor da mensagem "done"."""
    if cancel.is_set():
        raise Cancelled("Conversão cancelada.")
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    process = context.Process(target=target, args=(messages, task), daemon=True)
    process.start()
    try:
        ended = False
        while True:
            if cancel.is_set():
                raise Cancelled("Conversão cancelada.")
            try:
                kind, value = messages.get(timeout=0.1)
            except queue_module.Empty:
                if ended:
                    raise ConversionError(
                        f"O processo de conversão encerrou sem resposta (código "
                        f"{process.exitcode}). Pode ter faltado memória."
                    ) from None
                ended = not process.is_alive()
                continue
            if kind == "done":
                return value
            raise ConversionError(value)
    finally:
        process.join(timeout=0 if cancel.is_set() else 15)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
        if process.is_alive():
            process.kill()
            process.join()
        messages.close()
        messages.cancel_join_thread()


def human(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024
    return f"{size:.2f} GB".replace(".", ",")


def summary(outcome: Outcome) -> str:
    text = f"{human(outcome.before)} → {human(outcome.after)}"
    if outcome.before:
        change = (outcome.after - outcome.before) / outcome.before
        text += f" ({change:+.0%})"
    return text
