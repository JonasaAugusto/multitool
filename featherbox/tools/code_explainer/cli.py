"""Explicador pela linha de comando: ``python -m code_explainer.cli rotina.sql --linguagem SQL``."""

from __future__ import annotations

import argparse
import asyncio
import sys

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Explica um trecho de código linha a linha.")
    parser.add_argument("arquivo", help='código em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--linguagem", default="", help="linguagem do trecho: Python, COBOL...")
    add_ai(parser, "o código e a linguagem")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        request = logic.prepare(cli.read_text(args.arquivo), args.linguagem)
        result = asyncio.run(logic.explain(client_or_env(client), args.modelo, request))
        cli.write_output(args, f"{logic.render(result)}\n")
        if result.missing:
            print(f"Aviso: {len(result.missing)} linha(s) sem explicação.", file=sys.stderr)
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
