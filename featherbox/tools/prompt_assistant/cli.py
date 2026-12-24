"""Prompt pela linha de comando: ``python -m prompt_assistant.cli pedido.txt --destino codigo``."""

from __future__ import annotations

import argparse
import asyncio
import sys

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError, AIResponseError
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
from featherbox_kit.textdiff import TextTooLargeError

from . import logic, versions

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transforma um pedido em um prompt pronto para colar em outra IA."
    )
    parser.add_argument(
        "arquivo",
        help='pedido em UTF-8 (com --ajustar ou --comparar, um prompt pronto); "-" lê da entrada '
        "padrão",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--ajustar",
        metavar="TEXTO",
        help='muda um prompt pronto, por exemplo --ajustar "mais curto"; faz um pedido à IA',
    )
    mode.add_argument(
        "--comparar",
        metavar="ANTERIOR",
        help="mostra o que mudou do arquivo ANTERIOR para este; não usa IA nem envia nada",
    )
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
    add_preview(parser)
    add_confirmation(parser)
    add_ai(parser, "o pedido ou o prompt, o ajuste e as opções")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.comparar == "-" == args.arquivo:
        parser.error("só um dos dois textos pode vir da entrada padrão.")

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        if args.comparar is not None:
            cli.write_output(args, f"{_compare(args.comparar, args.arquivo)}\n")
            return
        text = cli.read_text(args.arquivo)
        options = (args.destino, args.idioma)
        personal = not args.sem_mascara
        if args.ajustar is None:
            request = logic.build_request(text, *options, personal=personal)
        else:
            request = logic.build_refinement(text, args.ajustar, (), *options, personal=personal)
        if args.ver_envio:
            show_sending(request.sending())
            return
        ready = client_or_env(client)
        confirm_sending(request.sending(), yes=args.sim)
        try:
            result = asyncio.run(logic.improve(ready, args.modelo, request))
        except AIResponseError as error:  # recusada, mas cobrada
            if args.uso:
                show_usage(error.usage)
            raise
        cli.write_output(args, f"{result.prompt}\n")
        if result.unchanged:
            print("Nada mudou: a IA devolveu o mesmo prompt.", file=sys.stderr)
        for warning in result.warnings:
            print(f"Aviso: {warning}", file=sys.stderr)
        if args.notas and (notes := logic.render_notes(result)):
            print(notes, file=sys.stderr)
        if args.uso:
            show_usage(result.usage, result.model)

    return cli.run(action, logic.PromptError, AIError, TextTooLargeError)


def _compare(old_file: str, new_file: str) -> str:
    texts = (cli.read_text(old_file), cli.read_text(new_file))
    old, new = (versions.Version(n, text, "", versions.EDITED) for n, text in enumerate(texts, 1))
    return versions.describe(old.prompt, versions.compare(old, new))


if __name__ == "__main__":
    raise SystemExit(main())
