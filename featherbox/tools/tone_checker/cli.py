"""Análise de tom pela linha de comando: ``python -m tone_checker.cli mensagem.txt``."""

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

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _report(result: logic.Review) -> str:
    text = f"{logic.TONES[result.tone]}\n\n{logic.render_analysis(result)}\n"
    if result.rewritten:
        text += f"\nREESCRITA\n{result.text}\n"
    return text


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Diz se uma mensagem soa agressiva ou confusa e, se pedido, reescreve."
    )
    parser.add_argument("arquivo", help='mensagem em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--contexto", default="", help="para quem é ou qual a situação")
    parser.add_argument(
        "--estilo",
        metavar="ARQUIVO",
        help="mensagens suas para a reescrita imitar; só é enviado com --reescrever e não é "
        "guardado",
    )
    parser.add_argument("--reescrever", action="store_true", help="pede também uma nova versão")
    add_ai(parser, "a mensagem, o contexto e, com --reescrever, o estilo")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo == args.estilo == "-":
        parser.error("só um dos arquivos pode vir da entrada padrão")

    def action() -> None:
        text = cli.read_text(args.arquivo)
        style = ""
        if args.estilo and args.reescrever:
            style = cli.read_text(args.estilo)
        elif args.estilo:
            print("Sem --reescrever, o estilo não é usado nem enviado.", file=sys.stderr)
        request = logic.prepare(
            text,
            context=args.contexto,
            style=style,
            rewrite=args.reescrever,
            personal=not args.sem_mascara,
        )
        if args.ver_envio:
            show_sending(request.sending())
            return
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        ready = client_or_env(client)
        confirm_sending(request.sending(), yes=args.sim)
        result = asyncio.run(logic.review(ready, args.modelo, request))
        if args.uso:
            show_usage(result.usage, result.model)
        if result.alerts:
            print("Confira antes de usar:", logic.render_alerts(result), sep="\n", file=sys.stderr)
        if words := logic.render_words(result):
            print(words, file=sys.stderr)
        cli.write_output(args, _report(result))

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
