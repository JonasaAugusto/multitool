"""Opções da placa de vídeo na linha de comando: ``--placa-de-video`` e a instalação, à parte."""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from . import cli, gpu
from .download import Progress, format_bytes


def add_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "placa de vídeo",
        "Opcional: usa um complemento da Microsoft, instalado à parte. O resultado é o mesmo, a "
        "menos de diferenças que não se veem.",
    )
    group.add_argument(
        "--placa-de-video",
        action="store_true",
        help="usa a placa de vídeo; se ela falhar, refaz no processador e avisa",
    )
    group.add_argument(
        "--instalar-placa-de-video",
        action="store_true",
        help=f"baixa o complemento ({format_bytes(gpu.WHEEL.size)}), se faltar; usar esta opção é "
        "aceitar os termos da Microsoft e a coleta de dados que eles descrevem",
    )


def prepare(args: argparse.Namespace, models_dir: Path) -> Path | None:
    """Instala, se foi pedido, e devolve a pasta do complemento, ou None para o processador.

    Levanta ``ModelError`` se a instalação falhar. Sem o complemento, avisa e segue.
    """
    if args.instalar_placa_de_video:
        _install(models_dir)
    if not args.placa_de_video:
        return None
    found = gpu.locate(models_dir)
    if found is None:
        _show(gpu.unsupported() or gpu.NOT_INSTALLED)
        _show("Para instalar, use --instalar-placa-de-video.")
    return found


def _install(models_dir: Path) -> None:
    if gpu.locate(models_dir):
        _show("O complemento da placa de vídeo já está instalado; será conferido.")
    else:
        _show(gpu.NOTICE)
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: gpu.install(models_dir, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Complemento da placa de vídeo pronto.")


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)
