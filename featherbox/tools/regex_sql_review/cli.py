"""Revisão pela linha de comando: ``python -m regex_sql_review.cli consulta.sql --tipo sql``."""

from __future__ import annotations

import argparse
import asyncio

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _report(review: logic.Review) -> str:
    text = logic.render(review)
    if review.suggestion:
        text += f"\n\nVERSÃO SUGERIDA\n{review.suggestion}"
    return f"{text}\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explica uma regex ou consulta SQL e aponta problemas. Nada é executado."
    )
    parser.add_argument("arquivo", help='trecho em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--tipo",
        choices=list(logic.KINDS),
        default="auto",
        help="tipo do trecho (padrão: auto, que detecta)",
    )
    parser.add_argument("--dialeto", default="", help="banco ou motor: PostgreSQL, Python (re)...")
    parser.add_argument("--contexto", default="", help="tabelas, índices, volume ou exemplos")
    add_ai(parser, "o trecho e o contexto")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        # A quebra de linha final é do arquivo, não da expressão regular.
        code = cli.read_text(args.arquivo).rstrip("\n")
        messages = logic.build_messages(code, args.tipo, args.dialeto, args.contexto)
        result = asyncio.run(logic.review(client_or_env(client), args.modelo, messages))
        cli.write_output(args, _report(result))
        if args.uso:
            show_usage(result.usage)

    return cli.run(action, logic.ReviewError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
