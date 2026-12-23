"""Paleta de cores pela linha de comando: ``python -m color_palette.cli foto.jpg --cores 6``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from featherbox_kit import cli

from . import logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai as cores principais de uma imagem, sem usar a internet."
    )
    parser.add_argument("imagem", help='arquivo de imagem; "-" lê da entrada padrão')
    parser.add_argument(
        "--cores",
        type=int,
        default=6,
        help=f"quantidade, de {logic.MIN_COUNT} a {logic.MAX_COUNT} (padrão: 6)",
    )
    parser.add_argument(
        "--diferenca",
        type=int,
        default=48,
        help="diferença mínima entre as cores, de 0 a 300 (padrão: 48)",
    )
    parser.add_argument(
        "--formato", choices=logic.FORMATS, help="padrão: o da extensão de --saida, ou txt"
    )
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    extension = args.saida.suffix.lower().lstrip(".") if args.saida else ""
    fmt = args.formato or (extension if extension in logic.FORMATS else "txt")
    if fmt == "png" and args.saida is None and sys.stdout.isatty():
        parser.error("PNG não pode ser mostrado no terminal; use --saida paleta.png")

    def action() -> None:
        cli.check_output(args)
        source = cli.read_bytes("-") if args.imagem == "-" else Path(args.imagem)
        palette = logic.extract(source, args.cores, min_distance=args.diferenca)
        cli.write_output(args, logic.export(palette.swatches, fmt))

    return cli.run(action, logic.PaletteError)


if __name__ == "__main__":
    raise SystemExit(main())
