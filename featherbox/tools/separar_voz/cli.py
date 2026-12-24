"""Separação pela linha de comando: ``python -m separar_voz.cli musica.mp3 --formato flac``."""

from __future__ import annotations

import argparse
import math
import multiprocessing
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from featherbox_kit import cli, media
from featherbox_kit.download import DownloadCancelled, ModelError, Progress, format_bytes

from . import audio, catalog, logic

_INTERRUPTED = 130


def _time(text: str) -> float:
    try:
        return media.parse_time(text)
    except media.MediaError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _duration(text: str) -> float:
    seconds = _time(text)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("a duração precisa ser maior que zero")
    return seconds


def _positive(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError("use um número inteiro a partir de 1")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Separa uma música em voz e instrumental, neste computador. Precisa do ffmpeg.",
        epilog=logic.QUALITY_NOTE,
    )
    parser.add_argument("arquivo", nargs="?", type=Path, help="música, ou vídeo com som")
    parser.add_argument(
        "--saida-pasta",
        type=Path,
        default=Path(),
        metavar="PASTA",
        help='onde salvar "NOME - voz" e "NOME - instrumental" (padrão: a pasta atual)',
    )
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar faixas que já existem"
    )
    parser.add_argument(
        "--formato",
        choices=list(audio.FORMATS),
        default=next(iter(audio.FORMATS)),
        help="formato das faixas (padrão: %(default)s)",
    )
    parser.add_argument(
        "--faixa", type=_positive, default=1, help="faixa de som do arquivo (padrão: 1)"
    )
    parser.add_argument(
        "--inicio",
        type=_time,
        default=0.0,
        metavar="TEMPO",
        help="separa só a partir deste ponto, como 83 ou 1:23",
    )
    parser.add_argument(
        "--duracao", type=_duration, metavar="TEMPO", help="separa só este tempo, como 20 ou 0:20"
    )
    parser.add_argument(
        "--threads", type=_positive, help="quantas threads usar (padrão: deixa um núcleo livre)"
    )
    parser.add_argument(
        "--modelos", type=Path, metavar="PASTA", help="pasta dos modelos (padrão: a do Featherbox)"
    )
    parser.add_argument(
        "--baixar-modelo", action="store_true", help="baixa o modelo se ele não existir"
    )
    return parser


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _about(model: catalog.Model) -> str:
    return (
        f"{model.title}: {format_bytes(model.file.size)}\n"
        f"Licença: {model.license_note}\n"
        f"Dados de treino: {model.data_note}\n"
        f"Qualidade: {model.quality_note}\n"
        f"Origem: https://huggingface.co/{model.repository}"
    )


def _download(model: catalog.Model, models_dir: Path) -> None:
    if catalog.locate(model, models_dir):
        # Um arquivo do tamanho certo e corrompido só é trocado se passar por ``download``.
        _show(f"O modelo já está em {models_dir}; será conferido.")
    else:
        _show(f"{_about(model)}\nDestino: {models_dir}")
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: catalog.download(model, models_dir, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Modelo pronto e conferido.")


def _spoken(seconds: float) -> str:
    if seconds < 60:
        return f"{math.ceil(seconds)} s"
    hours, minutes = divmod(math.ceil(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def _progress(status: logic.Status) -> Callable[[], tuple[str, float]]:
    """Andamento para ``cli.follow``, que repete a linha a cada texto novo.

    O tempo restante muda a cada bloco: aqui ele só é relido a cada 10%.
    """
    shown, text = None, ""

    def state() -> tuple[str, float]:
        nonlocal shown, text
        stage, fraction, remaining = status.stage, status.fraction, status.remaining
        current = (stage, int(fraction * 10), remaining is None)
        if current != shown:
            shown, text = current, stage
            if remaining:
                text += f" (faltam cerca de {_spoken(remaining)})"
        return text, fraction

    return state


def _run(args: argparse.Namespace) -> None:
    model = catalog.CHOSEN
    if model is None:
        raise logic.SeparationError(logic.NOT_CHOSEN)
    models_dir = args.modelos or logic.default_models_dir()
    excerpt = args.inicio > 0 or args.duracao is not None
    # Tudo que pode dar errado é conferido antes do download e da separação, que demoram.
    if args.arquivo is not None:
        if not args.saida_pasta.is_dir():
            raise logic.SeparationError(f"A pasta {args.saida_pasta} não existe.")
        names = audio.names(args.arquivo.stem, args.formato, excerpt=excerpt)
        voice, instrumental = (args.saida_pasta / name for name in names)
        logic.check_outputs(args.arquivo, voice, instrumental, replace=args.substituir)
        audio.read_info(args.arquivo)
    if args.baixar_modelo:
        _download(model, models_dir)
    if args.arquivo is None:
        return
    if catalog.locate(model, models_dir) is None:
        raise logic.SeparationError(
            f"O modelo não está em {models_dir}. Repita com --baixar-modelo para baixá-lo ou "
            f"indique outra pasta com --modelos.\n{_about(model)}"
        )
    _show(logic.QUALITY_NOTE)
    status, cancel = logic.Status(), threading.Event()

    def work() -> tuple[logic.Separated, audio.Saved]:
        with logic.workspace() as folder:
            result = logic.separate(
                args.arquivo,
                folder,
                model=model,
                models_dir=models_dir,
                track=args.faixa - 1,
                start=args.inicio,
                seconds=args.duracao,
                threads=args.threads,
                status=status,
                cancel=cancel,
            )
            saved = logic.save(
                result,
                voice,
                instrumental,
                format=args.formato,
                replace=args.substituir,
                excerpt=excerpt,
                status=status,
                cancel=cancel,
            )
        return result, saved

    result, saved = cli.follow(work, cancel, _progress(status), show_zero=False)
    for note in saved.notes:
        _show(f"Aviso: {note}")
    if excerpt:
        whole = logic.estimate(result, result.song.info.duration)
        _show(f"Separar a música inteira levaria cerca de {_spoken(whole)}.")
    print(saved.vocals)
    print(saved.instrumental)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not args.baixar_modelo:
        parser.error("informe a música a separar ou use --baixar-modelo")

    def action() -> int | None:
        try:
            return _run(args)
        except (KeyboardInterrupt, logic.Cancelled, DownloadCancelled):
            _show("Interrompido.")
            return _INTERRUPTED

    return cli.run(action, logic.SeparationError, audio.AudioError, ModelError)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
