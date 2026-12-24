"""Transcrição e ata pela linha de comando.

``python -m ata_reuniao.cli reuniao.mp4 --saida reuniao.txt`` só transcreve, neste computador. Com o
texto revisado, ``python -m ata_reuniao.cli reuniao.txt`` envia a transcrição à IA e entrega a ata.
"""

from __future__ import annotations

import argparse
import asyncio
import multiprocessing
import os
import sys
import threading
from pathlib import Path

from featherbox_kit import cli, cli_ai
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    Progress,
    format_bytes,
    total_size,
)
from featherbox_kit.files import FileError, check_destination, same_file, saving_to
from featherbox_kit.transcription import model

from . import audio, export, minutes, transcript

TEXTS = (".txt", ".srt", ".vtt")
MAX_PROGRESS = 200_000_000  # bytes
LANGUAGES = ("pt", "en", "es", "fr", "de", "it", "ja", "zh", "auto")


def _parser() -> argparse.ArgumentParser:
    size = format_bytes(total_size(model.FILES))
    parser = argparse.ArgumentParser(
        prog="ata_reuniao",
        description="Transcreve a gravação de uma reunião neste computador, com o horário de cada "
        "fala, e faz a ata de uma transcrição já revisada, com o trecho que comprova cada item.",
        epilog="O áudio nunca é enviado. Para a ata, a transcrição é enviada, com os dados "
        "pessoais reconhecidos trocados por marcadores; tenha o consentimento de quem participou.",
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
    parser.add_argument(
        "--revisado",
        type=Path,
        metavar="TEXTO",
        help="transcrição desta gravação, já revisada por você: faz a ata a partir dela",
    )
    parser.add_argument(
        "--confirmar-pessoas",
        action="store_true",
        help='confirma que "Ana: ..." no começo das falas diz quem falou',
    )
    parser.add_argument(
        "--andamento",
        type=Path,
        metavar="JSON",
        help="guarda ali cada resposta da IA assim que chega; repetir o comando só pede o que "
        "falta. O arquivo contém o que foi dito, sem máscara: apague-o depois",
    )
    parser.add_argument(
        "--formato", choices=("md", "txt"), default="md", help="formato da ata (padrão: md)"
    )
    cli_ai.add_preview(parser)
    cli_ai.add_ai(parser, "para fazer a ata, os textos da transcrição")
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


def _load_progress(path: Path, request: minutes.Request) -> None:
    if path.exists():
        with path.open("rb") as file:
            saved = file.read(MAX_PROGRESS + 1)
        if len(saved) > MAX_PROGRESS:
            raise minutes.InputError("O arquivo de andamento é grande demais.")
        count = minutes.load(request, saved.decode("utf-8"))
        _show(f"Respostas já recebidas antes: {count} de {len(request.parts)}.")
    else:
        check_destination(path)


def _save_progress(path: Path, request: minutes.Request) -> None:
    with saving_to(path, replace=True) as partial:
        partial.write_text(minutes.dump(request), "utf-8")


def _write_minutes(args: argparse.Namespace, source: Path, client: AIClient | None) -> int:
    read = _read(source)
    if args.confirmar_pessoas:
        read = transcript.with_speakers(read, True)
    elif read.speakers and not read.speakers_confirmed:
        names = ", ".join(read.speakers)
        _show(
            f"Aviso: {names}: parecem nomes de quem falou, mas não foram confirmados. "
            "Se forem, use --confirmar-pessoas."
        )
    for warning in read.warnings:
        _show(f"Aviso: {warning}")
    request = minutes.prepare(read, personal=not args.sem_mascara)
    if args.andamento is not None:
        _load_progress(args.andamento, request)
    if args.ver_envio:
        cli_ai.show_sending(minutes.preview(request))
        return 0

    if request.pending:
        client = cli_ai.client_or_env(client)
        if args.andamento is not None:  # se não der para gravar, é melhor saber antes de pagar
            _save_progress(args.andamento, request)
        _show(
            f"Enviando a transcrição à DeepSeek em {len(request.pending)} pedido(s). "
            "O áudio não é enviado."
        )

    def progress(done: int, total: int) -> None:
        _show(f"Partes recebidas: {done} de {total}")
        if args.andamento is not None:
            try:
                _save_progress(args.andamento, request)
            except (FileError, OSError):  # não perde o resto do que será pago
                _show("Aviso: não foi possível atualizar o arquivo de andamento.")

    try:
        result = asyncio.run(minutes.extract(client, args.modelo, request, on_progress=progress))
    except KeyboardInterrupt:
        if not request.replies:
            raise
        _show("Cancelado: a ata sai com as partes já recebidas.")
        result = minutes.assemble(request)
    if args.andamento is not None and request.errors:
        _save_progress(args.andamento, request)
    if args.uso:
        cli_ai.show_usage(result.usage, result.model)
    if not result.summaries:
        return cli.fail(f"nenhuma parte foi recebida. {result.missing[0][1]}")
    for label, reason in result.missing:
        _show(f"Aviso: ata incompleta, falta {label}: {reason}")
    unproven = sum(not item.proven for item in result.items)
    if unproven:
        _show(f"Aviso: itens sem trecho que comprove: {unproven}. Estão no fim da ata.")
    render = export.to_markdown if args.formato == "md" else export.to_text
    _deliver(args, render(result, request.transcript))
    return 0 if result.complete else 1


def _deliver(args: argparse.Namespace, text: str) -> None:
    try:
        cli.write_output(args, text)
    except (FileError, OSError):
        if args.saida is not None:  # demorou ou foi pago: o texto não pode se perder
            _show("Não foi possível salvar; o texto vai para a saída padrão.")
            sys.stdout.write(text)
        raise


def _check_paths(args: argparse.Namespace) -> None:
    inputs = [path for path in (args.arquivo, args.revisado) if path is not None]
    for option, path in (("--saida", args.saida), ("--andamento", args.andamento)):
        if path is not None and any(same_file(path, other) for other in inputs):
            raise minutes.InputError(f"{option} aponta para o próprio arquivo de entrada.")
    if args.saida and args.andamento and same_file(args.saida, args.andamento):
        raise minutes.InputError("--saida e --andamento apontam para o mesmo arquivo.")


def _run(args: argparse.Namespace, client: AIClient | None) -> int:
    source: Path | None = args.arquivo
    models_dir = args.modelos or default_models_dir()
    if source is None:
        _download(models_dir)
        return 0
    # O que pode dar errado é conferido antes da transcrição, que demora.
    if not source.is_file():
        return cli.fail(f"{source} não existe ou não é um arquivo.")
    _check_paths(args)
    if not args.ver_envio:
        cli.check_output(args)
    if not args.so_transcricao and (args.revisado or _is_text(source)):
        return _write_minutes(args, args.revisado or source, client)

    complete = True
    if _is_text(source):
        result = _read(source)
    else:
        recording = _from_recording(args, models_dir)
        result, complete = recording.transcript, recording.complete
    for warning in result.warnings:
        _show(f"Aviso: {warning}")
    _deliver(args, transcript.to_editable(result) + "\n")
    if not args.so_transcricao:
        _show(
            "Nada foi enviado. Para a ata, revise a transcrição num arquivo e repita com "
            "--revisado ARQUIVO.txt."
        )
    return 0 if complete else 1


def _is_text(path: Path) -> bool:
    return path.suffix.lower() in TEXTS


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not args.baixar_modelo:
        parser.error("informe a gravação ou a transcrição, ou use --baixar-modelo")
    if args.revisado is not None and args.so_transcricao:
        parser.error("--revisado serve para fazer a ata; não combina com --so-transcricao")
    if args.revisado is not None and (args.arquivo is None or _is_text(args.arquivo)):
        parser.error("--revisado acompanha uma gravação; se já tem o texto, informe só ele")
    making = args.arquivo is not None and (args.revisado or _is_text(args.arquivo))
    if args.ver_envio and (args.so_transcricao or not making):
        parser.error("--ver-envio precisa da transcrição em texto; ainda não há o que enviar")
    return cli.run(
        lambda: _run(args, client),
        audio.AudioError,
        transcript.TranscriptError,
        minutes.InputError,
        AIError,
        ModelError,
        DownloadCancelled,
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
