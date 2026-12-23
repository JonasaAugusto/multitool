"""Dados fictícios pela linha de comando: ``python -m fake_data.cli "3 produtos com preço"``."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

# O arquivo de --anterior não guarda o pedido que o gerou, e a conversa precisa de um.
_PREVIOUS_PROMPT = "Gere um conjunto de dados fictícios."


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera dados fictícios em JSON ou CSV a partir de uma descrição."
    )
    parser.add_argument("pedido", help='descrição ou ajuste; "-" lê da entrada padrão, em UTF-8')
    parser.add_argument(
        "--formato", choices=logic.FORMATS, default="json", help="formato da saída (padrão: json)"
    )
    parser.add_argument(
        "--anterior",
        metavar="DADOS.json",
        help="conjunto já gerado em JSON, que o pedido vai ajustar",
    )
    add_ai(parser, "o pedido e os dados de --anterior")
    cli.add_output(parser)
    return parser


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())


def _check_destination(args: argparse.Namespace) -> None:
    """Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado."""
    reads_file = args.anterior not in (None, "-")
    if reads_file and args.saida is not None and _same_file(Path(args.anterior), args.saida):
        raise logic.FakeDataError(
            "--saida é o mesmo arquivo de --anterior, e o resultado pode vir incompleto. "
            "Escolha outro nome em --saida; o conjunto anterior não foi alterado."
        )
    cli.check_output(args)


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.pedido == "-" and args.anterior == "-":
        parser.error("só um dos dois pode vir da entrada padrão: o pedido ou --anterior")

    def action() -> None:
        _check_destination(args)
        conversation = logic.Conversation()
        if args.anterior is not None:
            records = logic.load_records(cli.read_text(args.anterior))
            conversation = logic.Conversation(_PREVIOUS_PROMPT, records)
        prompt = cli.read_text("-") if args.pedido == "-" else args.pedido
        messages = logic.build_messages(prompt, conversation)
        reply = asyncio.run(logic.generate(client_or_env(client), args.modelo, messages))
        if args.uso:
            show_usage(reply.usage)
        if not reply.records:
            raise logic.FakeDataError(f"nenhum registro foi gerado. Resposta: {reply.message}")
        print(reply.message, file=sys.stderr)
        cli.write_output(args, logic.export(reply.records, args.formato))

    return cli.run(action, logic.FakeDataError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
