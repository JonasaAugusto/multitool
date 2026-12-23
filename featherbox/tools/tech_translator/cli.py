"""Tradução pela linha de comando: ``python -m tech_translator.cli LEIAME.md --direcao pt-en``."""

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
        description="Traduz texto técnico entre português e inglês, sem traduzir código."
    )
    parser.add_argument("arquivo", help='texto em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--direcao",
        choices=list(logic.DIRECTIONS),
        default="auto",
        help="sentido da tradução (padrão: auto, que detecta o idioma)",
    )
    parser.add_argument("--contexto", default="", help="assunto ou glossário: 'fila' = queue")
    add_ai(parser, "o texto e o contexto")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        if len(args.contexto.strip()) > logic.MAX_CONTEXT_CHARS:  # a lógica cortaria sem avisar
            raise logic.TranslationError(
                f"Contexto longo demais (máximo de {logic.MAX_CONTEXT_CHARS} caracteres)."
            )
        messages = logic.build_messages(cli.read_text(args.arquivo), args.direcao, args.contexto)
        result = asyncio.run(logic.translate(client_or_env(client), args.modelo, messages))
        cli.write_output(args, f"{result.text}\n")
        if result.truncated:
            print(
                "Aviso: a resposta foi cortada e a tradução está incompleta. Envie em partes.",
                file=sys.stderr,
            )
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.TranslationError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
