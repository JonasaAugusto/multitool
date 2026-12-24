"""Roteiro pela linha de comando: ``python -m pitch_outline.cli projeto.md --minutos 5``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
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
from featherbox_kit.files import same_file

from . import checking, logic, notes, slides

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sugere os slides de uma apresentação a partir de notas ou de um README, em "
        "Markdown ou PPTX."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "arquivo", nargs="?", help='notas ou README, em .md ou .txt; "-" lê da entrada padrão'
    )
    source.add_argument(
        "--de-markdown",
        metavar="ARQUIVO",
        help="gera o PPTX de uma estrutura já pronta e editada, sem IA nem chave",
    )
    parser.add_argument(
        "--formato",
        choices=("md", "pptx"),
        help="padrão: pptx com --de-markdown ou se --saida termina em .pptx; senão, md",
    )
    parser.add_argument("--publico", default="", help="para quem é: investidores, clientes...")
    parser.add_argument(
        "--minutos",
        type=int,
        default=10,
        help=f"duração, de {logic.MIN_MINUTES} a {logic.MAX_MINUTES} minutos (padrão: 10)",
    )
    parser.add_argument(
        "--sem-limpeza",
        action="store_true",
        help="não retira imagens, selos, HTML e código longo do .md antes do envio",
    )
    add_ai(parser, "as notas e o público")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _warn(*lines: str) -> None:
    if lines:
        print(*lines, sep="\n", file=sys.stderr, flush=True)


def _read(name: str, *, clean: bool) -> str:
    data = cli.read_bytes(name)
    if name == "-":  # sem nome não há como saber que é Markdown
        return notes.read("", data)
    if not clean:
        return notes.read(name, data)
    result = notes.open_notes(name, data)
    if result.removed:
        _warn(
            f"Retirado antes do envio: {', '.join(result.removed)}. Use --sem-limpeza para manter."
        )
    return result.text


def _check_destination(args: argparse.Namespace, source: str) -> None:
    cli.check_output(args)
    if args.saida is not None and source != "-" and same_file(args.saida, Path(source)):
        raise logic.InputError("a saída não pode ser o próprio arquivo de entrada.")


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    ready = args.de_markdown
    is_pptx = args.saida is not None and args.saida.suffix.lower() == ".pptx"
    fmt = args.formato or ("pptx" if ready is not None or is_pptx else "md")
    if ready is not None and (fmt == "md" or args.ver_envio):
        parser.error("--de-markdown só gera PPTX e não envia nada.")
    if fmt == "pptx" and args.saida is None and not args.ver_envio:
        parser.error("para gerar PPTX, informe --saida.")

    def convert() -> None:
        _check_destination(args, ready)
        outline = logic.from_markdown(_read(ready, clean=False))
        cli.write_output(args, slides.to_pptx(outline, now=datetime.now(UTC)))
        _warn("Sem as notas para comparar: números, nomes e fatos não foram conferidos.")

    def generate() -> None:
        text = _read(args.arquivo, clean=not args.sem_limpeza)
        request = logic.prepare(
            text, audience=args.publico, minutes=args.minutos, personal=not args.sem_mascara
        )
        if args.ver_envio:
            show_sending(request.sending())
            return
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        _check_destination(args, args.arquivo)
        ready = client_or_env(client)
        confirm_sending(request.sending(), yes=args.sim)
        result = asyncio.run(logic.generate(ready, args.modelo, request))
        if args.uso:
            show_usage(result.usage, result.model)
        review = checking.review(
            result, request.source, minutes=request.minutes, unsourced=result.unsourced
        )
        _warn(*result.warnings, *review.lines())
        markdown = logic.to_markdown(result)
        try:
            data = markdown if fmt == "md" else slides.to_pptx(result, now=datetime.now(UTC))
            cli.write_output(args, data)
        except Exception:
            if args.saida is not None:  # a resposta já foi paga: não se perde
                _warn("O arquivo não foi gravado; a estrutura recebida está na saída padrão.")
                sys.stdout.buffer.write(markdown.encode("utf-8", errors="replace"))
                sys.stdout.buffer.flush()
            raise

    return cli.run(generate if ready is None else convert, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
