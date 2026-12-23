"""Favicons pela linha de comando: ``python -m favicon_maker.cli logo.png --saida icones.zip``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from featherbox_kit import cli

from . import logic

_DEFAULTS = logic.Options()
_FIT = {"inteira": "pad", "recortar": "crop"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera favicons, ícones de app, manifesto e trecho HTML num ZIP, sem usar a "
        "internet.",
        epilog="SVG não é aceito aqui: convertê-lo depende da tela da ferramenta, que usa o Qt.",
    )
    parser.add_argument("imagem", help='PNG, JPG, WebP, BMP, GIF ou TIFF; "-" lê da entrada padrão')
    parser.add_argument(
        "--enquadramento",
        choices=_FIT,
        default="inteira",
        help="imagem inteira com sobras ou centro recortado (padrão: inteira)",
    )
    parser.add_argument(
        "--margem", type=int, default=_DEFAULTS.padding, help="%% de cada lado, de 0 a 40"
    )
    parser.add_argument(
        "--fundo",
        default=_DEFAULTS.background,
        help="pinta o fundo de todos os ícones, em #RRGGBB (padrão: transparente)",
    )
    parser.add_argument(
        "--fundo-opaco",
        default=_DEFAULTS.solid,
        help="fundo dos ícones Apple e maskable, em #RRGGBB (padrão: %(default)s)",
    )
    parser.add_argument(
        "--tema", default=_DEFAULTS.theme, help="cor do tema, em #RRGGBB (padrão: %(default)s)"
    )
    parser.add_argument("--nome", default=_DEFAULTS.name, help="nome do site ou app no manifesto")
    cli.add_output(parser)
    return parser


def _source(name: str) -> Path | bytes:
    if name == "-":
        return cli.read_bytes(name)
    if Path(name).suffix.lower() == ".svg":
        raise logic.IconError(
            "converter SVG depende da tela da ferramenta, que usa o Qt. Abra o arquivo por ela "
            "ou exporte-o antes como PNG de 512 px ou mais."
        )
    return Path(name)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.saida is None and sys.stdout.isatty():
        parser.error("o ZIP não pode ser mostrado no terminal; use --saida icones.zip")

    def action() -> None:
        cli.check_output(args)
        options = logic.Options(
            fit=_FIT[args.enquadramento],
            padding=args.margem,
            background=args.fundo,
            solid=args.fundo_opaco,
            name=args.nome,
            theme=args.tema,
        )
        result = logic.generate(_source(args.imagem), options)
        for warning in result.warnings:
            print(f"Aviso: {warning}", file=sys.stderr)
        cli.write_output(args, result.data)

    return cli.run(action, logic.IconError)


if __name__ == "__main__":
    raise SystemExit(main())
