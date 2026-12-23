"""Prompt pela linha de comando: ``python -m prompt_assistant.cli pedido.txt --destino codigo``."""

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
    parser = argparse.ArgumentParser(
        description="Transforma um pedido em um prompt pronto para colar em outra IA."
    )
    parser.add_argument("arquivo", help='pedido em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--destino",
        choices=list(logic.TARGETS),
        default="geral",
        help="tipo de IA que vai receber o prompt (padrão: geral)",
    )
    parser.add_argument(
        "--idioma",
        choices=list(logic.LANGUAGES),
        default="pt",
        help="idioma do prompt (padrão: pt)",
    )
    parser.add_argument(
        "--notas",
        action="store_true",
        help="mostra no stderr o que foi melhorado e o que falta informar",
    )
    add_ai(parser, "o pedido e as opções")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        text = cli.read_text(args.arquivo)
        messages = logic.build_messages(text, args.destino, args.idioma)
        result = asyncio.run(logic.improve(client_or_env(client), args.modelo, messages))
        cli.write_output(args, f"{result.prompt}\n")
        if args.notas and (notes := logic.render_notes(result)):
            print(notes, file=sys.stderr)
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.PromptError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
