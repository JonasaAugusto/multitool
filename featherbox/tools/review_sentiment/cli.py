"""Análise pela linha de comando: ``python -m review_sentiment.cli comentarios.txt``."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError, Usage
from featherbox_kit.ai_cost import describe
from featherbox_kit.cli_ai import (
    URL_VARIABLE,
    SendingRefused,
    add_ai,
    add_confirmation,
    add_preview,
    client_or_env,
    confirm_sending,
    deepseek_client,
    show_sending,
    show_usage,
)

from . import logic, table

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Classifica comentários e resume os pontos que se repetem."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("arquivo", nargs="?", help='comentários em UTF-8; "-" lê da entrada padrão')
    source.add_argument("--csv", metavar="ARQUIVO", help='tabela com os comentários; "-" também')
    source.add_argument(
        "--resumir",
        metavar="ANALISE",
        help="resumo geral com IA de uma análise gravada com --formato json; envia só a contagem "
        "e os nomes dos temas (novo pedido pago)",
    )
    parser.add_argument("--coluna", help="nome ou número da coluna (padrão: a que tem mais texto)")
    parser.add_argument(
        "--sem-cabecalho", action="store_true", help="a primeira linha do CSV já é um comentário"
    )
    parser.add_argument(
        "--formato",
        choices=("texto", "csv", "json"),
        default="texto",
        help="relatório em texto (padrão), tabela com todas as linhas ou, em json, a análise "
        "inteira, para usar depois em --resumir",
    )
    parser.add_argument(
        "--completar",
        action="store_true",
        help="pede de novo, uma única vez, só o que ficou sem classificação (novo pedido pago)",
    )
    add_preview(parser)
    add_confirmation(parser)
    add_ai(parser, "os comentários")
    cli.add_output(parser)
    return parser


def _warn(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _column(found: table.Table, asked: str | None) -> int:
    """Posição da coluna: pelo nome ou, se nenhum for igual, pelo número a partir de 1."""
    if asked is None:
        return found.suggested()
    names = [name.casefold() for name in found.columns]
    same = [index for index, name in enumerate(names) if name == asked.strip().casefold()]
    if len(same) == 1:
        return same[0]
    if same:
        numbers = ", ".join(str(index + 1) for index in same)
        raise logic.InputError(f"Há mais de uma coluna com esse nome; use o número: {numbers}.")
    if asked.isdecimal() and 1 <= int(asked) <= len(names):
        return int(asked) - 1
    listed = ", ".join(f"{number} {name}" for number, name in enumerate(found.columns, 1))
    raise logic.InputError(f"A coluna não existe. Colunas: {listed}.")


def _open(args: argparse.Namespace) -> table.Selection:
    header = not args.sem_cabecalho
    if args.csv == "-":
        found = table.read(sys.stdin.buffer.read(table.MAX_BYTES + 1), header=header)
    else:
        found = table.load(Path(args.csv), header=header)
    column = _column(found, args.coluna)
    source = found.select(column)
    for note in found.notes:
        _warn(note)
    _warn(f"Coluna dos comentários: {found.columns[column]}, com {len(source.reviews)}.")
    if source.empty:
        _warn(f"{source.empty} linha(s) sem comentário não são enviadas.")
    return source


def _priced_model(args: argparse.Namespace, client: AIClient | None) -> str | None:
    """O modelo que será cobrado, se der para saber: outro cliente ou endereço tem outro preço."""
    if args.modelo or client is not None or os.environ.get(URL_VARIABLE, "").strip():
        return args.modelo
    from featherbox_kit.deepseek import DeepSeekModel  # só aqui: --help não carrega httpx

    return DeepSeekModel.FLASH.value


def _announce(request: logic.Request, model: str | None) -> None:
    tokens = logic.preview(request).tokens
    _warn(
        f"Enviando {request.total} pedido(s), entrada: até cerca de {tokens} tokens. "
        "A resposta é cobrada à parte."
    )
    _cost(tokens, model)


def _cost(tokens: int, model: str | None) -> None:
    if cost := describe(model or "", Usage(input_tokens=tokens)):
        _warn(cost.replace("Custo:", "Custo da entrada:", 1))


def _send(
    client: AIClient, args: argparse.Namespace, request: logic.Request, keep: Callable, priced: Any
) -> logic.Report:
    confirm_sending(logic.preview(request), yes=args.sim)
    _announce(request, priced)

    def progress(number: int, total: int) -> None:
        if total > 1:
            _warn(f"Pedido {number} de {total}")

    report = asyncio.run(
        logic.analyze(client, args.modelo, request, on_progress=progress, on_partial=keep)
    )
    keep(report)
    for warning in report.warnings:
        _warn(f"Aviso: {warning}")
    return report


def _result(args: argparse.Namespace, report: logic.Report, source: Any) -> bytes | str:
    if args.formato == "csv":
        return table.write(report, source)
    return logic.to_json(report) if args.formato == "json" else f"{logic.render(report)}\n"


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.csv is None and (args.coluna is not None or args.sem_cabecalho):
        parser.error("--coluna e --sem-cabecalho só valem com --csv")
    if args.resumir is not None and args.completar:
        parser.error("--completar não vale com --resumir")
    arrived: list[logic.Report] = []

    def action() -> int:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        source = _open(args) if args.csv is not None else None
        personal = not args.sem_mascara
        if args.resumir is not None:
            saved = logic.from_json(cli.read_text(args.resumir))
            request = logic.summarize(saved, personal=personal)
        else:
            content = source.reviews if source else cli.read_text(args.arquivo)
            request = logic.prepare(content, personal=personal)
        priced = _priced_model(args, client)
        if args.ver_envio:
            shown = logic.preview(request)
            show_sending(shown)
            _cost(shown.tokens, priced)
            return 0
        ready = client_or_env(client)
        stopped = False
        try:
            report = _send(ready, args, request, arrived.append, priced)
            if args.completar and report.missing and not report.stopped:
                rest = logic.complete(report, personal=personal)
                _send(ready, args, rest, arrived.append, priced)
        except SendingRefused as refused:
            if not arrived:
                raise
            _warn(f"O que faltou não foi pedido: {refused}")  # o que já foi pago é entregue
        except KeyboardInterrupt:
            if not arrived:
                raise
            stopped = True
        report = arrived[-1]
        if args.resumir is not None and report.open_summary:
            return cli.fail("o resumo não foi feito; a análise gravada continua igual.")
        if report.missing:
            _warn(
                f"Aviso: {len(report.missing)} de {len(report.reviews)} comentários estão "
                f"{logic.UNCLASSIFIED}."
            )
        cli.write_output(args, _result(args, report, source))
        if report.open_summary:
            _warn("Resumo geral com IA, opcional: grave com --formato json e use --resumir.")
        if args.uso:
            show_usage(report.usage, priced)
        return cli.fail("cancelado; o que já havia chegado foi entregue.") if stopped else 0

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
