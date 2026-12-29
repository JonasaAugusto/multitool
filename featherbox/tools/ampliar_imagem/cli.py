"""Ampliação pela linha de comando: ``python -m ampliar_imagem.cli foto.jpg --saida maior.png``."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from featherbox_kit import cli, cli_gpu
from featherbox_kit.download import ModelError, Progress, format_bytes
from featherbox_kit.files import check_destination, same_file, saving_to

from . import images, logic, model, worker


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Aumenta a resolução de uma imagem com o Real-ESRGAN, neste computador.",
        epilog=logic.WARNING,
    )
    parser.add_argument("arquivo", nargs="?", type=Path, help="imagem a ampliar; só é lida")
    parser.add_argument(
        "--fator", type=int, choices=logic.FACTORS, default=2, help="quantas vezes (padrão: 2)"
    )
    parser.add_argument(
        "--qualidade",
        choices=list(model.MODELS),
        default="rapido",
        help="maximo demora muito mais (padrão: rapido)",
    )
    parser.add_argument("--saida", type=Path, help="arquivo a criar: .png, .jpg ou .webp")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    parser.add_argument(
        "--modelos",
        type=Path,
        help="pasta dos modelos (padrão: a do Featherbox, se existir)",
    )
    sizes = " ou ".join(
        f"{format_bytes(chosen.file.size)} no {quality}" for quality, chosen in model.MODELS.items()
    )
    parser.add_argument(
        "--baixar-modelo",
        action="store_true",
        help=f"baixa da internet o modelo da qualidade escolhida, se faltar ({sizes})",
    )
    cli_gpu.add_arguments(parser)
    return parser


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _describe(quality: str) -> str:
    chosen = model.MODELS[quality]
    return f"{chosen.license_note}\nTamanho: {format_bytes(chosen.file.size)}."


def _check(source: Path, destination: Path, options: logic.Options, replace: bool) -> None:
    """Tudo que pode dar errado, antes do download e da ampliação, que demoram."""
    info = logic.inspect(source)
    size = logic.output_size(info, options)
    if same_file(source, destination):
        raise logic.UpscaleError("--saida aponta para a própria imagem. Escolha outro arquivo.")
    images.check_output(destination, *size, alpha=info.alpha)
    check_destination(destination, replace=replace)
    problem = logic.memory_problem()
    if problem:
        raise logic.UpscaleError(problem)


def _get_model(models_dir: Path, quality: str, allowed: bool) -> None:
    """Garante o modelo no disco. Só usa a internet com ``allowed``."""
    if model.locate(models_dir, quality):
        if allowed:
            _show("O modelo já está neste computador; nada foi baixado.")
        return
    if not allowed:
        raise logic.UpscaleError(
            f"o modelo da qualidade {quality} não está em {models_dir}.\n{_describe(quality)}\n"
            "Repita com --baixar-modelo para baixar, ou indique outra pasta com --modelos."
        )
    _show(f"{_describe(quality)}\nDestino: {models_dir}")
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: model.download(models_dir, quality, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Modelo baixado e conferido.")


def main(argv: list[str] | None = None, *, target: Callable[..., None] = worker.run) -> int:
    """``target`` é o que roda no processo separado; os testes o trocam por um sem modelo."""
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo is None and not (args.baixar_modelo or args.instalar_placa_de_video):
        parser.error("informe a imagem a ampliar ou use --baixar-modelo")
    if args.arquivo is not None and args.saida is None:
        parser.error("informe em --saida o arquivo a criar")
    options = logic.Options(args.fator, args.qualidade)
    models_dir = args.modelos or logic.default_models_dir(quality=args.qualidade)

    def action() -> None:
        if args.arquivo is not None:
            _check(args.arquivo, args.saida, options, args.substituir)
        if args.arquivo is not None or args.baixar_modelo:
            _get_model(models_dir, args.qualidade, args.baixar_modelo)
        gpu = cli_gpu.prepare(args, models_dir)
        if args.arquivo is None:
            return
        _show(f"Atenção: {logic.WARNING}")
        status, cancel = logic.Status(), threading.Event()
        with saving_to(args.saida, replace=args.substituir) as partial:
            result = cli.follow(
                lambda: logic.enlarge(
                    args.arquivo,
                    partial,
                    options,
                    models_dir,
                    status=status,
                    cancel=cancel,
                    gpu=gpu,
                    target=target,
                ),
                cancel,
                lambda: (status.stage, status.fraction),
                show_zero=False,
            )
        for note in result.notes:
            _show(f"Aviso: {note}")
        _show(f"Salvo em {args.saida} ({result.width} x {result.height}).")

    return cli.run(action, logic.UpscaleError, ModelError)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
