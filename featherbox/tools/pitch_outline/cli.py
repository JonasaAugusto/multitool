"""Roteiro pela linha de comando: ``python -m pitch_outline.cli projeto.md --minutos 5``."""

from __future__ import annotations

import argparse
import asyncio

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sugere os slides de uma apresentação, em Markdown."
    )
    parser.add_argument("arquivo", help='descrição do projeto em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--publico", default="", help="para quem é: investidores, clientes...")
    parser.add_argument(
        "--minutos",
        type=int,
        default=10,
        help=f"duração, de {logic.MIN_MINUTES} a {logic.MAX_MINUTES} minutos (padrão: 10)",
    )
    add_ai(parser, "a descrição e o público")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        request = logic.prepare(
            cli.read_text(args.arquivo), audience=args.publico, minutes=args.minutos
        )
        result = asyncio.run(logic.generate(client_or_env(client), args.modelo, request))
        cli.write_output(args, logic.to_markdown(result))
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
