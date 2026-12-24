"""Corretor pela linha de comando: ``python -m proofreader.cli texto.md --objetivo README``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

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

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Corrige ortografia e gramática em português do Brasil."
    )
    parser.add_argument("arquivo", help='texto em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--objetivo", default="", help="tipo de texto: README, mensagem formal...")
    parser.add_argument("--mudancas", action="store_true", help="mostra no stderr o que mudou")
    parser.add_argument(
        "--aceitar-tudo",
        action="store_true",
        help="usa o texto da IA inteiro, até as mudanças que podem apagar ou alterar conteúdo",
    )
    add_ai(parser, "o texto e o objetivo")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _keep_original(args: argparse.Namespace) -> None:
    """O original é a única forma de desfazer uma correção errada: nunca é o destino."""
    if args.saida is None or args.arquivo == "-" or not args.saida.exists():
        return
    if args.saida.samefile(Path(args.arquivo)):
        raise logic.InputError("--saida é o próprio original. Escolha outro arquivo.")


def _report(result: logic.Correction, args: argparse.Namespace) -> None:
    """Avisos no stderr, sempre; a lista de mudanças, só se pedida."""
    if args.mudancas:
        print(logic.render_changes(result, accepted_all=args.aceitar_tudo), file=sys.stderr)
    elif result.alerts:
        print(logic.render_alerts(result), file=sys.stderr)
    waiting = sum(bool(change.risk) for change in result.changes)
    if waiting and not args.aceitar_tudo:
        print(
            f"Mudanças que ficaram fora do texto: {waiting}. Veja-as com --mudancas; "
            "--aceitar-tudo usa o texto da IA inteiro.",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        def prepare() -> logic.Request:
            text = cli.read_text(args.arquivo)
            return logic.prepare(text, args.objetivo, personal=not args.sem_mascara)

        if args.ver_envio:
            show_sending(logic.preview(prepare()))
            return
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        _keep_original(args)
        request = prepare()
        ready = client_or_env(client)
        confirm_sending(logic.preview(request), yes=args.sim)
        result = asyncio.run(logic.correct(ready, args.modelo, request))
        text = result.full_text if args.aceitar_tudo else result.text
        cli.write_output(args, f"{text}\n")
        _report(result, args)
        if args.uso:
            show_usage(result.usage, result.model)

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
