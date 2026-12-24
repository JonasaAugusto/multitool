"""Redução de ruído pela linha de comando.

``python -m reduzir_ruido.cli aula.mp4 --trecho 1:20 --saida ouvir.wav`` trata só um trecho, para
ouvir antes; sem ``--trecho``, trata o arquivo inteiro.
"""

from __future__ import annotations

import argparse
import math
import multiprocessing
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from featherbox_kit import cli, media
from featherbox_kit.download import DownloadCancelled, ModelError, Progress, format_bytes
from featherbox_kit.files import same_file, saving_to

from . import logic, model

_SIZE = format_bytes(model.FILE.size)


def _strength(text: str) -> float:
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        value = math.nan
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("use um número de 0 a 100")
    return value


def _track(text: str) -> int:
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError("use um número a partir de 1")
    return int(text)


def _time(text: str) -> float:
    try:
        return media.parse_time(text)
    except media.MediaError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reduz o ruído de fala em áudio ou vídeo, neste computador, com o ffmpeg "
        "instalado. O original nunca é alterado e o vídeo não é recodificado.",
        epilog=f"{logic.QUALITY_WARNING} Para isso, use --trecho.",
    )
    parser.add_argument("arquivo", nargs="?", type=Path, help="áudio ou vídeo com ruído")
    parser.add_argument(
        "--metodo",
        choices=logic.METHODS,
        default="modelo",
        help=f"modelo: feito para voz, precisa ser baixado uma vez ({_SIZE}). rapido: "
        f"{logic.FAST_NOTE[0].lower()}{logic.FAST_NOTE[1:-1]} (padrão: modelo)",
    )
    parser.add_argument(
        "--intensidade",
        type=_strength,
        default=logic.DEFAULT_STRENGTH,
        metavar="0-100",
        help="0 é o som original; 100, só o tratado, para ruído muito forte e constante "
        "(padrão: %(default)s)",
    )
    parser.add_argument(
        "--trecho",
        type=_time,
        metavar="INICIO",
        help=f"trata só {logic.SAMPLE_SECONDS} segundos a partir desse instante e grava um WAV "
        "para ouvir antes",
    )
    parser.add_argument(
        "--faixa",
        type=_track,
        default=1,
        metavar="N",
        help="faixa de som, se houver mais de uma (padrão: 1)",
    )
    parser.add_argument("--saida", type=Path, help="arquivo a criar")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    parser.add_argument(
        "--modelos",
        type=Path,
        help=f"pasta que contém {model.FOLDER}/ (padrão: a do Featherbox, se existir)",
    )
    parser.add_argument(
        "--baixar-modelo", action="store_true", help=f"baixa o modelo ({_SIZE}) se ele não existir"
    )
    return parser


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _about_model() -> str:
    return (
        f"{model.LICENSE_NOTE}\nTamanho: {_SIZE}. Origem: https://huggingface.co/{model.REPOSITORY}"
    )


def _download(models_dir: Path) -> None:
    if model.locate(models_dir):
        _show(f"O modelo já está em {models_dir}; nada foi baixado.")
        return
    _show(f"{_about_model()}\nDestino: {models_dir}")
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: model.download(models_dir, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Modelo baixado e verificado.")


def _check_output(args: argparse.Namespace, info: media.Info) -> None:
    if same_file(args.saida, args.arquivo):
        raise logic.NoiseError("O arquivo original nunca é alterado. Escolha outro destino.")
    suffixes = (".wav",) if args.trecho is not None else logic.output_suffixes(info)
    if args.saida.suffix.lower() not in suffixes:
        raise logic.NoiseError(f"Use --saida com um nome terminado em {' ou '.join(suffixes)}.")
    cli.check_output(args)


def _run(args: argparse.Namespace) -> None:
    models_dir = args.modelos or logic.default_models_dir()
    # Tudo que pode dar errado é conferido antes do download e do tratamento, que demoram.
    if args.arquivo is not None:
        _check_output(args, logic.read_info(args.arquivo))
    if args.baixar_modelo:
        _download(models_dir)
    if args.arquivo is None:
        return
    if args.metodo == "modelo" and not model.locate(models_dir):
        raise logic.NoiseError(
            f"O modelo não está em {models_dir}. Repita com --baixar-modelo para baixá-lo, indique "
            f"outra pasta com --modelos ou use --metodo rapido.\n{_about_model()}"
        )
    _show(logic.QUALITY_WARNING)
    if args.metodo == "modelo":
        _show(logic.MUSIC_WARNING)
    if args.trecho is None:
        _show("Para ouvir antes de tratar tudo: --trecho INICIO --saida ouvir.wav")

    status, cancel = logic.Status("Lendo o arquivo"), threading.Event()

    def follow[T](function: Callable[[], T]) -> T:
        return cli.follow(
            function, cancel, lambda: (status.stage, status.fraction), show_zero=False
        )

    # A gravação fica na área temporária só enquanto o programa roda.
    with (
        saving_to(args.saida, replace=args.substituir) as partial,
        tempfile.TemporaryDirectory(prefix="reduzir_ruido-") as name,
    ):
        result = follow(lambda: _treat(args, models_dir, Path(name), partial, status, cancel))
    for note in result.notes:
        _show(f"Aviso: {note}")
    _show(f"Salvo em {args.saida} ({media.format_time(result.duration)})")


def _treat(
    args: argparse.Namespace,
    models_dir: Path,
    folder: Path,
    partial: Path,
    status: logic.Status,
    cancel: threading.Event,
) -> logic.Result:
    excerpt = args.trecho is not None
    audio = logic.extract(
        args.arquivo,
        folder,
        track=args.faixa - 1,
        start=args.trecho or 0.0,
        seconds=logic.SAMPLE_SECONDS if excerpt else None,
        status=status,
        cancel=cancel,
    )
    treated = logic.clean(
        audio, folder, method=args.metodo, models_dir=models_dir, status=status, cancel=cancel
    )
    if not excerpt:
        return logic.export(audio, treated, args.intensidade, partial, status=status, cancel=cancel)
    seconds = audio.samples / logic.dsp.RATE
    logic.mix_sample(audio, treated, args.intensidade, 0, seconds, partial)
    return logic.Result(partial, seconds, ())


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not args.baixar_modelo:
        parser.error("informe o arquivo a tratar ou use --baixar-modelo")
    if args.arquivo is not None and args.saida is None:
        parser.error("informe o arquivo a criar com --saida")
    return cli.run(lambda: _run(args), logic.NoiseError, ModelError, DownloadCancelled)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
