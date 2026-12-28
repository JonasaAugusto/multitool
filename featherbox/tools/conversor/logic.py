"""Planejamento e execução das conversões, sem Qt.

Reuso fora do app: `run(Job((Path("foto.png"),), "pdf"), pasta_de_trabalho)`.
"""

from __future__ import annotations

import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path

from featherbox_kit import h264
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from . import formats, media, pool, worker
from .formats import ConversionError
from .media import Cancelled


@dataclass(frozen=True)
class Job:
    sources: tuple[Path, ...]
    target: str
    mode: str = "converter"  # "converter" | "compactar"
    quality: str = "media"
    max_side: int = 0  # 0 = manter a resolução
    merge: bool = True  # várias imagens para PDF: um arquivo só
    gpu: bool = False  # vídeo em H.264 na placa de vídeo, se ela passar no teste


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


def encodes_h264(job: Job) -> bool:
    """Se algum arquivo vira vídeo H.264, o único caso em que a placa de vídeo pode ajudar."""
    return job.target in media.H264_TARGETS and needs_ffmpeg(job)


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
    """Gera o resultado dentro de workdir. Bloqueia: chame fora da thread da interface.

    Duas ou mais imagens são convertidas ao mesmo tempo (``pool.convert_all``), com o mesmo
    resultado, na mesma ordem, de uma por vez. Com ``job.gpu``, o vídeo em H.264 é codificado na
    placa de vídeo; se ela não passar no teste ou falhar, é feito no processador, como sem a
    opção, e ``notes`` avisa.
    """
    validate(job)
    cancel = cancel or threading.Event()
    status = status or Status()
    if needs_ffmpeg(job):
        ffmpeg = ffmpeg or media.find_program("ffmpeg")
        if not ffmpeg:
            raise ConversionError(
                f"Áudio e vídeo precisam do ffmpeg. Instale com: {media.INSTALL_FFMPEG}"
            )
    encoder, unavailable = "", ()
    if job.gpu and encodes_h264(job):
        status.stage = "Conferindo a placa de vídeo…"
        encoder, unavailable = h264.choose(ffmpeg, True, cancel)
    elif job.gpu:
        unavailable = ("A placa de vídeo só é usada em vídeo MP4, MKV ou MOV: não fez diferença.",)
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
    notes: list[str] = list(unavailable)
    count = len(job.sources)
    together = _together(job)
    converted: dict[int, str | ConversionError | None] = {}
    finished = 0  # a fração só cresce, mesmo com as imagens adiantadas
    for index, source in enumerate(job.sources):
        if cancel.is_set():
            raise Cancelled("Conversão cancelada.")
        fallen: tuple[str, ...] = ()
        if index in together:
            if not converted:
                converted = _all_together(job, together, workdir, cancel, status, finished)
                finished += len(together)
            outcome = converted[index]
            if not isinstance(outcome, str):  # o primeiro erro, na ordem, como numa por vez
                raise outcome or ConversionError("A conversão foi interrompida.")
            path = Path(outcome)
            name = _name(job, source, path)
        else:
            status.stage = f"{source.name} ({index + 1} de {count})" if count > 1 else source.name

            def progress(fraction: float, base: int = finished) -> None:
                status.fraction = (base + fraction) / count

            progress(0.0)
            path, name, fallen = _one(
                job, source, _folder(workdir, index), cancel, progress, ffmpeg, encoder
            )
            notes += [f"{source.name}: {note}" if count > 1 else note for note in fallen]
            progress(1.0)
            finished += 1
        if job.mode == "compactar":
            size, original = path.stat().st_size, source.stat().st_size
            if count == 1:
                _check_gain(job, original, size, bool(encoder) and not fallen)
            elif size >= original:
                notes.append(f"{source.name} já estava compacto: mantido como era.")
                path, name = source, source.name
        results.append((path, name))

    if count == 1:
        path, name = results[0]
        if path == job.sources[0]:  # quem recebe o resultado pode movê-lo: nunca o original
            path = Path(shutil.copy2(path, _folder(workdir, 0) / path.name))
        return Outcome(path, name, before, path.stat().st_size, notes)
    from .compress import make_zip

    status.stage = "Reunindo os resultados num ZIP…"
    package = workdir / "lote.zip"
    make_zip(results, package)
    label = "compactados" if job.mode == "compactar" else "convertidos"
    return Outcome(package, f"{label}-{count}-arquivos.zip", before, package.stat().st_size, notes)


def _together(job: Job) -> tuple[int, ...]:
    """Posições das imagens que podem andar ao mesmo tempo: duas ou mais, cada uma com a sua saída.

    Áudio e vídeo ficam um por vez (o ffmpeg já usa todos os núcleos), e documentos também.
    """
    positions = tuple(
        index
        for index, source in enumerate(job.sources)
        if formats.category_of(formats.extension(source)) == formats.IMAGE
        and job.target != "zip"
        and not _is_copy(job, formats.extension(source))
    )
    return positions if len(positions) > 1 else ()


def _all_together(
    job: Job,
    positions: tuple[int, ...],
    workdir: Path,
    cancel: threading.Event,
    status: Status,
    finished: int,
) -> dict[int, str | ConversionError | None]:
    count = len(job.sources)

    def done(ready: int) -> None:
        status.stage = f"Imagens: {ready} de {len(positions)} prontas"
        status.fraction = (finished + ready) / count

    done(0)
    tasks = [
        _task(job, (job.sources[index],), _folder(workdir, index) / f"saida.{job.target}")
        for index in positions
    ]
    return dict(zip(positions, pool.convert_all(tasks, cancel=cancel, done=done), strict=True))


def _folder(workdir: Path, index: int) -> Path:
    folder = workdir / f"{index:04d}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _check_gain(job: Job, before: int, after: int, on_gpu: bool = False) -> None:
    if job.mode == "compactar" and after >= before:
        hint = "Tente uma qualidade menor ou outro formato."
        if on_gpu:
            hint = "Tente sem a placa de vídeo, que gera arquivos maiores, ou uma qualidade menor."
        raise ConversionError(
            f"Não houve ganho: o resultado teria {human(after)} e o original tem "
            f"{human(before)}. {hint}"
        )


def _one(
    job: Job, source: Path, folder: Path, cancel, progress, ffmpeg, encoder: str = ""
) -> tuple[Path, str, tuple[str, ...]]:
    """Caminho, nome e o aviso de que a placa de vídeo falhou e o vídeo foi refeito."""
    ext = formats.extension(source)
    if _is_copy(job, ext):
        return source, source.name, ()
    # Nome fixo na pasta de trabalho: o do usuário só é aplicado no fim.
    destination = folder / f"saida.{job.target}"
    fallen: tuple[str, ...] = ()
    if formats.engine_for(ext, job.target) == "ffmpeg":

        def convert(chosen: str) -> None:
            args = (ffmpeg, source, destination, job.target, job.quality, job.max_side)
            media.run(*args, cancel, progress, chosen)

        on_gpu = encoder if job.target in media.H264_TARGETS else ""
        _, fallen = h264.with_fallback(
            convert,
            on_gpu,
            errors=(ConversionError,),
            cancelled=(Cancelled,),
        )
        path = destination
    else:
        path = _python(job, (source,), destination, cancel)
    return path, _name(job, source, path), fallen


def _name(job: Job, source: Path, path: Path) -> str:
    suffix = "-compactado" if job.mode == "compactar" else ""
    return f"{source.stem}{suffix}{path.suffix}"


def _task(job: Job, sources, destination: Path) -> dict[str, object]:
    return {
        "sources": [str(s) for s in sources],
        "destination": str(destination),
        "target": job.target,
        "mode": job.mode,
        "quality": job.quality,
        "max_side": job.max_side,
    }


def _python(job: Job, sources, destination: Path, cancel: threading.Event) -> Path:
    task = _task(job, sources, destination)
    try:
        return Path(run_process(worker.run, task, cancel=cancel, name="conversão"))
    except ProcessCancelled:
        raise Cancelled("Conversão cancelada.") from None
    except ProcessError as error:
        raise ConversionError(str(error)) from error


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
