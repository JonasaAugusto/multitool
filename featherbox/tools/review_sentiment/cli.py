"""Análise pela linha de comando: ``python -m review_sentiment.cli comentarios.txt``."""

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
        description="Classifica comentários e resume os pontos que se repetem."
    )
    parser.add_argument("arquivo", help='comentários em UTF-8; "-" lê da entrada padrão')
    add_ai(parser, "os comentários")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        request = logic.prepare(cli.read_text(args.arquivo))
        result = asyncio.run(logic.analyze(client_or_env(client), args.modelo, request))
        cli.write_output(args, f"{logic.render(result)}\n")
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
