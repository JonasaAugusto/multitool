"""Transcrição pela linha de comando: ``python -m ata_reuniao.cli reuniao.mp4 --so-transcricao``.

Nada sai do computador. Nomes reservados para a ata, que ainda não existe aqui: ``--ver-envio``,
``--revisado``, ``--modelo`` e ``--formato``.
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
import threading
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    Progress,
    format_bytes,
    total_size,
)
from featherbox_kit.files import FileError, same_file
from featherbox_kit.transcription import model

from . import audio, transcript

TEXTS = (".txt", ".srt", ".vtt")
LANGUAGES = ("pt", "en", "es", "fr", "de", "it", "ja", "zh", "auto")


def _parser() -> argparse.ArgumentParser:
    size = format_bytes(total_size(model.FILES))
    parser = argparse.ArgumentParser(
        prog="ata_reuniao",
        description="Transcreve a gravação de uma reunião neste computador, com o horário de cada "
        "fala, ou lê uma transcrição pronta. O áudio nunca é enviado.",
    )
    parser.add_argument(
        "arquivo", nargs="?", type=Path, help="gravação (áudio ou vídeo) ou texto TXT, SRT ou VTT"
    )
    parser.add_argument(
        "--so-transcricao",
        action="store_true",
        help="entrega a transcrição com horários, pronta para revisar, sem usar IA de fora",
    )
    parser.add_argument(
        "--idioma",
        choices=LANGUAGES,
        default="pt",
        help="idioma falado na gravação; auto detecta (padrão: pt)",
    )
    parser.add_argument(
        "--modelos",
        type=Path,
        help=f"pasta que contém {model.FOLDER}/ (padrão: a do Featherbox, se existir)",
    )
    parser.add_argument(
        "--baixar-modelo",
        action="store_true",
        help=f"baixa o modelo de transcrição ({size}, licença MIT) se ele não existir",
    )
    cli.add_output(parser)
    return parser


def default_models_dir() -> Path:
    """Pasta própria, fora do app; quem procura o modelo olha antes a comum. Não cria nada."""
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "ata_reuniao" / "modelos"


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _download(models_dir: Path) -> None:
    shared = model.shared_dir(models_dir)
    if found := model.locate(shared):
        _show(f"O modelo já está em {found[0]}; nada foi baixado.")
        return
    folder = shared / model.FOLDER
    _show(
        f"Modelo Whisper large-v3: {format_bytes(total_size(model.FILES))}, licença MIT.\n"
        f"Origem: https://huggingface.co/{model.REPOSITORY}\nDestino: {folder}"
    )
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: model.download(folder, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Modelo baixado e verificado.")


def _transcribe(source: Path, models_dir: Path, language: str) -> audio.AudioResult:
    status, cancel = audio.Status(), threading.Event()
    done: list[audio.AudioResult] = []

    def work() -> None:
        done.append(
            audio.transcribe(source, models_dir, language=language, status=status, cancel=cancel)
        )

    try:
        cli.follow(work, cancel, lambda: (status.stage, status.fraction))
    except KeyboardInterrupt:
        if not done:  # nenhuma fala saiu antes do Ctrl+C
            raise
    return done[0]


def _from_recording(args: argparse.Namespace, models_dir: Path) -> audio.AudioResult:
    try:
        return _transcribe(args.arquivo, models_dir, args.idioma)
    except audio.ModelMissing as error:
        # Só aqui: gravação que não serve é recusada antes de baixar gigabytes.
        if not args.baixar_modelo:
            raise audio.ModelMissing(
                f"{error} Repita com --baixar-modelo, ou indique outra pasta com --modelos."
            ) from None
    _download(models_dir)
    return _transcribe(args.arquivo, models_dir, args.idioma)


def _read(source: Path) -> transcript.Transcript:
    with source.open("rb") as file:
        data = file.read(transcript.MAX_BYTES + 1)
    return transcript.parse(transcript.decode(data), source.name)


def _run(args: argparse.Namespace) -> int:
    source: Path | None = args.arquivo
    models_dir = args.modelos or default_models_dir()
    if source is None:
        _download(models_dir)
        return 0
    # O que pode dar errado é conferido antes da transcrição, que demora.
    if not source.is_file():
        return cli.fail(f"{source} não existe ou não é um arquivo.")
    if args.saida is not None and same_file(args.saida, source):
        return cli.fail("--saida aponta para o próprio arquivo de entrada.")
    cli.check_output(args)

    complete = True
    if source.suffix.lower() in TEXTS:
        result = _read(source)
    else:
        recording = _from_recording(args, models_dir)
        result, complete = recording.transcript, recording.complete
    for warning in result.warnings:
        _show(f"Aviso: {warning}")
    text = transcript.to_editable(result) + "\n"
    try:
        cli.write_output(args, text)
    except (FileError, OSError):
        if args.saida is not None:  # a transcrição demora: o texto não pode se perder
            _show("Não foi possível salvar; o texto vai para a saída padrão.")
            sys.stdout.write(text)
        raise
    return 0 if complete else 1


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not args.baixar_modelo:
        parser.error("informe a gravação ou a transcrição, ou use --baixar-modelo")
    if args.arquivo is not None and not args.so_transcricao:
        parser.error("por enquanto só há a transcrição: use --so-transcricao")
    return cli.run(
        lambda: _run(args),
        audio.AudioError,
        transcript.TranscriptError,
        ModelError,
        DownloadCancelled,
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
