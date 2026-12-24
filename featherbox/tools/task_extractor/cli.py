"""Extração pela linha de comando: ``python -m task_extractor.cli email.txt --formato csv``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, date, datetime

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_confirmation,
    add_preview,
    client_or_env,
    confirm_sending,
    deepseek_client,
    show_sending,
    show_usage,
)

from . import ics, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai as tarefas de uma mensagem, com prioridade, prazo e responsável."
    )
    parser.add_argument("arquivo", help='mensagem em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--formato",
        choices=list(ics.FORMATS),
        default="md",
        help="formato da lista (padrão: md); ics é um arquivo de calendário",
    )
    parser.add_argument(
        "--hoje",
        type=date.fromisoformat,
        metavar="AAAA-MM-DD",
        help="data de referência para calcular “sexta”, “amanhã” (padrão: a de hoje)",
    )
    add_ai(parser, "o texto da mensagem e a data")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _report(request: logic.Request, result: logic.Extraction) -> None:
    """O que conferir, no stderr."""
    lines = list(result.warnings)
    if result.questions:
        lines += ["Pontos a confirmar:", *(f"• {question}" for question in result.questions)]
    if doubts := [task for task in result.tasks if task.issues]:
        lines += ["Tarefas a conferir:"]
        lines += [f"• {task.title}: {'; '.join(task.issues)}" for task in doubts]
    if any(task.due for task in result.tasks):
        lines.append(f"Data de referência dos prazos: {logic.day(request.today)}.")
    if lines:
        print(*lines, sep="\n", file=sys.stderr)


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
        ready = client_or_env(client)
        confirm_sending(request.sending(), yes=args.sim)
        result = asyncio.run(logic.extract(ready, args.modelo, request))
        if args.uso:
            show_usage(result.usage, result.model)
        _report(request, result)
        if not result.tasks:
            raise logic.TaskError("nenhuma tarefa encontrada nessa mensagem; nada foi gerado.")
        if args.formato == "ics":
            data, left_out = ics.to_ics(result.tasks, now=datetime.now(UTC))
            print(ics.report(result.tasks, left_out), file=sys.stderr)
        else:
            data = logic.export(result.tasks, args.formato)
        cli.write_output(args, data)
        if result.missing:
            raise logic.TaskError("lista incompleta; só o que chegou da IA foi gerado.")

    return cli.run(action, logic.TaskError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
