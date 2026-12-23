"""Resumo pela linha de comando: ``python -m pdf_summary.cli edital.pdf --foco prazos``."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

import httpx

from featherbox_kit import cli, net
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import fetch, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Resume um PDF, uma página pública ou um texto.",
        epilog="Com --so-texto, só extrai o texto: não usa IA nem chave. Com --url, este "
        "computador acessa o site; endereços locais ou privados são recusados.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "arquivo", nargs="?", help='PDF, HTML ou texto deste computador; "-" lê da entrada padrão'
    )
    source.add_argument("--url", help="página, PDF ou texto público; sem esquema, usa https")
    parser.add_argument("--foco", default="", help="o que priorizar: prazos, requisitos, riscos")
    parser.add_argument(
        "--so-texto", action="store_true", help="mostra o texto extraído, sem enviar nada à IA"
    )
    add_ai(parser, "o texto extraído e o foco")
    cli.add_output(parser)
    return parser


def main(
    argv: list[str] | None = None,
    client: AIClient | None = None,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """``resolver`` e ``transport`` trocam o DNS e a rede nos testes."""
    cli.setup_streams()
    args = _parser().parse_args(argv)

    async def load() -> logic.Document:
        if args.url is not None:
            return logic.extract_download(
                await fetch.fetch(args.url, resolver=resolver, transport=transport)
            )
        if args.arquivo == "-":
            return logic.extract_content("entrada padrão", cli.read_bytes("-"))
        return logic.read_file(Path(args.arquivo))

    def action() -> None:
        # Antes de baixar e de enviar: destino, foco e chave.
        cli.check_output(args)
        if len(args.foco.strip()) > logic.MAX_FOCUS_CHARS:  # a lógica cortaria sem avisar
            raise logic.SummaryError(
                f"Foco longo demais (máximo de {logic.MAX_FOCUS_CHARS} caracteres)."
            )
        ai = None if args.so_texto else client_or_env(client)
        document = asyncio.run(load())
        if document.truncated:
            print("Aviso: o conteúdo era grande demais; só o início foi lido.", file=sys.stderr)
        usage = None
        if ai is None:
            text = f"{document.text}\n"
        else:
            summary = asyncio.run(logic.summarize(ai, args.modelo, document, args.foco))
            text, usage = logic.render(summary, document), summary.usage
        # O documento é de terceiros: sem códigos que mexam no terminal.
        cli.write_output(args, _CONTROL.sub("", text))
        if args.uso and usage is not None:
            show_usage(usage)

    return cli.run(action, logic.SummaryError, net.NetError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
