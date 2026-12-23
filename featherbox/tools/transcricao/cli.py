"""Transcrição pela linha de comando: ``python -m transcricao.cli fala.mp3 --formato srt``."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import threading
from collections.abc import Callable
from concurrent import futures
from pathlib import Path
from typing import Any

from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    Progress,
    format_bytes,
    total_size,
)
from featherbox_kit.transcription import cuda, model, system

from . import logic

_POLL = 0.2  # segundos entre as leituras do andamento


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcreve áudio ou vídeo com o Whisper large-v3, neste computador."
    )
    parser.add_argument("arquivo", nargs="?", type=Path, help="áudio ou vídeo a transcrever")
    parser.add_argument(
        "--formato", choices=logic.FORMATS, default="txt", help="formato do texto (padrão: txt)"
    )
    parser.add_argument(
        "--idioma",
        choices=[code for code, _ in logic.LANGUAGES],
        default="auto",
        help="idioma falado (padrão: auto, que detecta)",
    )
    parser.add_argument(
        "--tarefa",
        choices=list(logic.TASKS),
        default="transcrever",
        help="traduzir gera o texto em inglês (padrão: transcrever)",
    )
    parser.add_argument(
        "--dispositivo",
        choices=("auto", "cpu", "cuda"),
        default="auto",
        help="onde processar; cuda é a GPU NVIDIA (padrão: auto)",
    )
    parser.add_argument("--saida", type=Path, help="arquivo a criar; sem ela, usa a saída padrão")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    parser.add_argument(
        "--modelos",
        type=Path,
        help=f"pasta que contém {model.FOLDER}/ (padrão: a do Featherbox, se existir)",
    )
    parser.add_argument(
        "--baixar-modelo",
        action="store_true",
        help=f"baixa o modelo ({format_bytes(total_size(model.FILES))}) se ele não existir",
    )
    return parser


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _fail(message: str) -> int:
    print(f"Erro: {message}", file=sys.stderr)
    return 1


def _follow(function: Callable[[], Any], cancel: threading.Event, state: Callable[[], tuple]):
    """Roda numa thread e mostra o andamento a cada etapa nova ou 10%. Ctrl+C cancela e espera."""
    with futures.ThreadPoolExecutor(1) as pool:
        future = pool.submit(function)
        shown: tuple = ()
        try:
            while True:
                finished = futures.wait([future], _POLL).done
                stage, fraction = state()
                current = (stage, int(fraction * 10))
                if stage and current != shown:
                    shown = current
                    _show(f"{stage} {fraction:.0%}")
                if finished:
                    return future.result()
        except BaseException:
            cancel.set()
            raise


def _download(models_dir: Path) -> None:
    folder = models_dir / model.FOLDER
    _show(
        f"Modelo Whisper large-v3: {format_bytes(total_size(model.FILES))}, licença MIT.\n"
        f"Origem: https://huggingface.co/{model.REPOSITORY}\nDestino: {folder}"
    )
    progress, cancel = Progress(), threading.Event()
    _follow(
        lambda: model.download(folder, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Modelo baixado e verificado.")


def _transcribe(source: Path, folder: Path, ffmpeg: str, models_dir: Path, args) -> logic.Result:
    libraries = (cuda.folder(models_dir),)
    device = system.choose_device(
        args.dispositivo, system.detect_gpu(), system.has_cuda_libraries(libraries)
    )
    _show(f"Usando {device.note}")
    status, cancel = logic.Status(), threading.Event()
    return _follow(
        lambda: logic.transcribe(
            source,
            folder,
            ffmpeg=ffmpeg,
            device=device.device,
            compute_type=device.compute_type,
            language=args.idioma,
            task=logic.TASKS[args.tarefa],
            cpu_fallback=args.dispositivo == "auto",
            cuda_dirs=libraries,
            status=status,
            cancel=cancel,
        ),
        cancel,
        lambda: (status.stage, status.fraction),
    )


def _save(target: Path, text: str, replace: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w" if replace else "x", encoding="utf-8", newline="\n") as file:
        file.write(text)


def _run(args: argparse.Namespace) -> int:
    source, target = args.arquivo, args.saida
    # Tudo que pode dar errado é conferido antes do download e da transcrição, que demoram.
    if source is not None:
        if not source.is_file():
            return _fail(f"{source} não existe ou não é um arquivo.")
        if target is not None and target.exists():
            if target.is_dir():
                return _fail(f"{target} é uma pasta; informe um nome de arquivo.")
            if target.samefile(source):
                return _fail("--saida aponta para a própria gravação.")
            if not args.substituir:
                return _fail(f"{target} já existe; use --substituir para trocar.")
        ffmpeg = system.find_program("ffmpeg")
        if not ffmpeg:
            return _fail(f"o ffmpeg não foi encontrado. Instale com: {system.INSTALL_FFMPEG}")

    models_dir = args.modelos or logic.default_models_dir()
    found = model.locate(models_dir)
    if args.baixar_modelo:
        if found:
            _show(f"O modelo já está em {found[0]}; nada foi baixado.")
        else:
            _download(models_dir)
            found = model.locate(models_dir)
    if source is None:
        return 0
    if not found:
        size = format_bytes(total_size(model.FILES))
        return _fail(
            f"o modelo não está em {models_dir}. Repita com --baixar-modelo para baixar {size}, "
            "ou indique outra pasta com --modelos."
        )

    result = _transcribe(source, found[0], ffmpeg, models_dir, args)
    if not result.segments:
        return _fail("Nenhuma fala foi reconhecida no arquivo; nada foi salvo.")
    text = logic.render(result.segments, args.formato)
    if target is None:
        sys.stdout.write(text)
        return 0
    try:
        _save(target, text, args.substituir)
    except OSError as error:
        sys.stdout.write(text)  # a transcrição demora: o texto não pode se perder
        reason = error.strerror or error
        return _fail(f"não foi possível salvar em {target} ({reason}); o texto foi mostrado aqui.")
    _show(f"Salvo em {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not args.baixar_modelo:
        parser.error("informe o arquivo a transcrever ou use --baixar-modelo")
    try:
        return _run(args)
    except (KeyboardInterrupt, logic.Cancelled, DownloadCancelled):
        print("Interrompido.", file=sys.stderr)
        return 130
    except (logic.TranscriptionError, ModelError, system.DeviceError) as error:
        return _fail(str(error))
    except OSError as error:
        return _fail(f"não foi possível ler ou gravar: {error.strerror or error}")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
