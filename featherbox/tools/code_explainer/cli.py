"""Explicador pela linha de comando: ``python -m code_explainer.cli rotina.sql --linguagem SQL``."""

from __future__ import annotations

import argparse
import asyncio
import sys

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

from . import followup, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explica um código linha a linha ou responde uma pergunta sobre ele."
    )
    parser.add_argument("arquivo", help='código em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--linguagem", default="", help="linguagem do trecho: Python, COBOL...")
    parser.add_argument(
        "--pergunta", help="só responde esta pergunta sobre o código, sem explicar linha a linha"
    )
    add_ai(parser, "o código, a linguagem e a pergunta")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _warn(*lines: str) -> None:
    if lines:
        print(*lines, sep="\n", file=sys.stderr, flush=True)


def _explain(args: argparse.Namespace, client: AIClient | None, code: str) -> None:
    request = logic.prepare(code, args.linguagem, personal=not args.sem_mascara)
    if args.ver_envio:
        show_sending(request.sending())
        return
    # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
    cli.check_output(args)
    ready = client_or_env(client)
    confirm_sending(request.sending(), yes=args.sim)
    result = asyncio.run(
        logic.explain(
            ready,
            args.modelo,
            request,
            on_progress=lambda number, total: _warn(f"Pedido {number} de {total}"),
        )
    )
    if args.uso:
        show_usage(result.usage, result.model)
    _warn(*(f"Aviso: {problem}" for problem in result.problems))
    cli.write_output(args, f"{logic.render(result)}\n")
    if result.failed:
        raise logic.InputError("explicação incompleta; só o que chegou da IA foi gerado.")


def _ask(args: argparse.Namespace, client: AIClient | None, code: str) -> None:
    thread = followup.Thread(code, args.linguagem)
    question = thread.prepare(args.pergunta, personal=not args.sem_mascara)
    _warn(question.coverage)
    if args.ver_envio:
        show_sending(question.sending())
        return
    cli.check_output(args)
    ready = client_or_env(client)
    confirm_sending(question.sending(), yes=args.sim)
    answer = asyncio.run(followup.ask(ready, args.modelo, question))
    if args.uso:
        show_usage(answer.usage, answer.model)
    _warn(*(f"Aviso: {warning}" for warning in answer.warnings))
    cli.write_output(args, f"{followup.render(question, answer)}\n")


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        code = cli.read_text(args.arquivo)
        if args.pergunta is None:
            _explain(args, client, code)
        else:
            _ask(args, client, code)

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
