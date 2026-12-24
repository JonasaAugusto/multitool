"""Cores e fontes pela linha de comando: ``python -m paleta_site.cli https://exemplo.com``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import httpx

from featherbox_kit import cli, net

from . import fetch, logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai cores, fontes e variáveis de cor do HTML e do CSS, com o papel das "
        "cores (fundo, texto e destaque), sem executar JavaScript.",
        epilog="Com um endereço, este computador acessa o site e as folhas de estilo que ele "
        "referencia; endereços locais ou privados são recusados. Com --arquivo, nada usa a rede.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("url", nargs="?", help="página pública; sem esquema, usa https")
    source.add_argument("--arquivo", help='HTML ou CSS deste computador; "-" lê da entrada padrão')
    parser.add_argument(
        "--formato", choices=("json", "css", "texto"), default="texto", help="padrão: texto"
    )
    cli.add_output(parser)
    return parser


def _read_local(name: str) -> logic.Palette:
    text = logic.decode(cli.read_bytes(name)).lstrip("\ufeff")
    suffix = Path(name).suffix.lower()
    # Sem uma extensão conhecida, decide pelo começo: CSS não começa com "<".
    if suffix in (".html", ".htm", ".xhtml") or (
        suffix != ".css" and text.lstrip().startswith("<")
    ):
        return logic.analyze_html(text)
    return logic.analyze([text])


def main(
    argv: list[str] | None = None,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """``resolver`` e ``transport`` trocam o DNS e a rede nos testes."""
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        cli.check_output(args)
        if args.arquivo is not None:
            palette = _read_local(args.arquivo)
        else:
            palette = asyncio.run(fetch.extract(args.url, resolver=resolver, transport=transport))
        if args.formato == "json":
            data = logic.to_json(palette) + b"\n"
        elif args.formato == "css":
            data = logic.to_css(palette)
        else:
            data = logic.to_text(palette)
        cli.write_output(args, data)
        warnings = list(palette.warnings)
        if not palette.colors and not palette.fonts:
            warnings.append("Nenhuma cor ou fonte no HTML/CSS.")
        for warning in warnings:
            print(f"Aviso: {warning}", file=sys.stderr)

    return cli.run(action, net.NetError)


if __name__ == "__main__":
    raise SystemExit(main())
