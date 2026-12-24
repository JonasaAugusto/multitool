"""Tradução pela linha de comando: ``python -m tech_translator.cli LEIAME.md --direcao pt-en``."""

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

from . import glossary, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Traduz texto técnico entre português e inglês. Código, links e variáveis não "
        "são enviados e voltam como estavam; o que não voltar é avisado."
    )
    parser.add_argument("arquivo", help='texto em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--direcao",
        choices=list(logic.DIRECTIONS),
        default="auto",
        help="sentido da tradução (padrão: auto, que detecta o idioma)",
    )
    parser.add_argument("--contexto", default="", help="assunto do texto, para a IA consultar")
    parser.add_argument(
        "--glossario",
        metavar="TERMOS.txt",
        help='arquivo com um termo por linha, "português = inglês": fila = queue',
    )
    parser.add_argument(
        "--traduzir-comentarios",
        action="store_true",
        help="traduz os comentários dos blocos de código, que então são enviados",
    )
    parser.add_argument(
        "--proteger-linhas",
        action="store_true",
        help="não envia nem traduz as linhas que parecem código fora de cercas e crases",
    )
    add_ai(parser, "o texto, o contexto e os termos do glossário que aparecem nele")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def progress(number: int, total: int) -> None:
        if total > 1:
            print(f"Pedido {number} de {total}", file=sys.stderr, flush=True)

    def action() -> int:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        terms = glossary.parse_lines(cli.read_text(args.glossario)) if args.glossario else ()
        job = logic.prepare(
            cli.read_text(args.arquivo),
            args.direcao,
            args.contexto,
            terms=terms,
            comments=args.traduzir_comentarios,
            personal=not args.sem_mascara,
            protect_lines=args.proteger_linhas,
        )
        if job.loose and not args.proteger_linhas:
            print(
                "Aviso: parece código fora de cercas e será traduzido: "
                f"{logic.quote_lines(job.loose)}. "
                "Para manter como está, use --proteger-linhas.",
                file=sys.stderr,
                flush=True,
            )
        if args.ver_envio:
            show_sending(logic.preview(job))
            return 0
        ready = client_or_env(client)
        confirm_sending(logic.preview(job), yes=args.sim)
        result = asyncio.run(logic.translate(ready, args.modelo, job, on_start=progress))
        for warning in result.warnings:
            print(f"Aviso: {warning}", file=sys.stderr)
        cli.write_output(args, result.text if result.text.endswith("\n") else f"{result.text}\n")
        if args.uso:
            show_usage(result.usage, result.model)
        if result.truncated:
            print(
                "Erro: a tradução está incompleta. O que faltou está no original, entre "
                f"“{logic.UNTRANSLATED}” e “{logic.UNTRANSLATED_END}”.",
                file=sys.stderr,
            )
        return int(result.truncated)

    return cli.run(action, logic.TranslationError, glossary.GlossaryError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
