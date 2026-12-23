"""O que mais ocupa uma pasta, no terminal: ``python -m espaco_disco.cli PASTA``."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from featherbox_kit import cli

from . import logic

_SHOWN_ERRORS = 10
_REFRESH = 2.0  # segundos entre as linhas de andamento


def _limit(text: str) -> int:
    value = int(text)
    if not 1 <= value <= logic.LARGEST_FILES:
        raise argparse.ArgumentTypeError(f"use um número de 1 a {logic.LARGEST_FILES}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mostra as pastas e os arquivos que mais ocupam espaço. Só lê: não apaga, não "
        "move e não altera nada, e nada sai do computador. Links e junções não são seguidos, e "
        "arquivos que estão só na nuvem não são baixados.",
        allow_abbrev=False,
    )
    parser.add_argument("pasta", type=Path, metavar="PASTA", help="pasta a analisar")
    parser.add_argument(
        "--limite",
        type=_limit,
        default=20,
        metavar="N",
        help="quantas pastas e quantos arquivos listar (padrão: 20)",
    )
    parser.add_argument("--json", action="store_true", help="resultado em JSON, em bytes")
    cli.add_output(parser)
    return parser


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number:,} {singular if number == 1 else plural}".replace(",", ".")


def _files(number: int) -> str:
    return _count(number, "arquivo", "arquivos")


def _stage(progress: logic.Progress) -> Callable[[], tuple[str, float]]:
    """Andamento para ``cli.follow``: só a contagem, porque o total não é conhecido."""
    text = ""
    updated = time.monotonic()

    def state() -> tuple[str, float]:
        nonlocal text, updated
        now = time.monotonic()
        if now - updated >= _REFRESH:
            updated = now
            size = logic.format_size(progress.allocated)
            text = f"Analisando: {_files(progress.files)}, {size}"
        return text, 0.0

    return state


def _text(report: logic.Report, limit: int) -> str:
    root = report.root
    lines = [
        f"Pasta: {logic.visible(root.path())}",
        f"Ocupado no disco: {logic.format_size(root.allocated)} em {_files(root.file_count)}",
        f"Tamanho do conteúdo: {logic.format_size(root.logical)}",
    ]
    if report.online_only_logical:
        lines.append(f"Só na nuvem: {logic.format_size(report.online_only_logical)}")
    if report.links_skipped:
        lines.append(f"Links e junções não seguidos: {report.links_skipped}")
    folders = logic.largest_folders(report, limit)
    if folders:
        lines += ["", "Maiores pastas (cada uma inclui as subpastas)"]
        for folder in folders:
            mark = " (incompleta)" if folder.partial else ""
            size = logic.format_size(folder.allocated)
            lines.append(f"{size:>12}  {logic.visible(folder.path())}{mark}")
    if report.largest_files:
        lines += ["", "Maiores arquivos"]
        for path, item in report.largest_files[:limit]:
            mark = " (só na nuvem)" if item.online_only else ""
            lines.append(f"{logic.format_size(item.allocated):>12}  {logic.visible(path)}{mark}")
    return "\n".join(lines) + "\n"


def _json(report: logic.Report, limit: int) -> str:
    root = report.root
    data = {
        "pasta": root.path(),
        "ocupado": root.allocated,
        "conteudo": root.logical,
        "arquivos": root.file_count,
        "so_na_nuvem": report.online_only_logical,
        "links_ignorados": report.links_skipped,
        "erros": report.error_count,
        "incompleta": root.partial,
        "maiores_pastas": [
            {
                "caminho": folder.path(),
                "ocupado": folder.allocated,
                "conteudo": folder.logical,
                "arquivos": folder.file_count,
                "incompleta": folder.partial,
            }
            for folder in logic.largest_folders(report, limit)
        ],
        "maiores_arquivos": [
            {
                "caminho": path,
                "ocupado": item.allocated,
                "conteudo": item.logical,
                "so_na_nuvem": item.online_only,
            }
            for path, item in report.largest_files[:limit]
        ],
    }
    # Em ASCII, o caminho fica exato para outro programa e nenhum caractere engana no terminal.
    return json.dumps(data, indent=2) + "\n"


def _warn(report: logic.Report) -> None:
    if not report.error_count:
        return
    for error in report.errors[:_SHOWN_ERRORS]:
        print(f"Aviso: {error}", file=sys.stderr)
    total = _count(report.error_count, "item não pôde ser lido", "itens não puderam ser lidos")
    print(f"Aviso: {total}; o espaço real pode ser maior.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        cli.check_output(args)
        progress, cancel = logic.Progress(), threading.Event()
        report = cli.follow(
            lambda: logic.scan(args.pasta, progress, cancel),
            cancel,
            _stage(progress),
            show_zero=False,
        )
        _warn(report)
        cli.write_output(args, (_json if args.json else _text)(report, args.limite))

    return cli.run(action, logic.DiskError)


if __name__ == "__main__":
    raise SystemExit(main())
