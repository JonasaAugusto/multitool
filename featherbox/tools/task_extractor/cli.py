"""Extração pela linha de comando: ``python -m task_extractor.cli email.txt --formato csv``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_preview,
    client_or_env,
    deepseek_client,
    show_sending,
    show_usage,
)

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai as tarefas de uma mensagem, com prioridade, prazo e responsável."
    )
    parser.add_argument("arquivo", help='mensagem em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--formato", choices=list(logic.FORMATS), default="md", help="formato da lista (padrão: md)"
    )
    parser.add_argument(
        "--hoje",
        type=date.fromisoformat,
        metavar="AAAA-MM-DD",
        help="data usada para calcular prazos relativos (padrão: a de hoje)",
    )
    add_ai(parser, "o texto da mensagem e a data")
    add_preview(parser)
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        text = cli.read_text(args.arquivo)
        request = logic.prepare(text, args.hoje, personal=not args.sem_mascara)
        if args.ver_envio:
            show_sending(request.sending())
            return
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        result = asyncio.run(logic.extract(client_or_env(client), args.modelo, request))
        if args.uso:
            show_usage(result.usage, result.model)
        if result.questions:
            print(
                "Pontos a confirmar:",
                *(f"• {q}" for q in result.questions),
                sep="\n",
                file=sys.stderr,
            )
        if not result.tasks:
            raise logic.TaskError("nenhuma tarefa encontrada nessa mensagem; nada foi gerado.")
        cli.write_output(args, logic.export(result.tasks, args.formato))

    return cli.run(action, logic.TaskError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
