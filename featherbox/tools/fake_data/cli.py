"""Dados fictícios pela linha de comando: ``python -m fake_data.cli "3 produtos com preço"``.

Com ``--esquema`` as linhas são geradas sem IA, sem chave e sem rede.
"""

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
from featherbox_kit.files import check_destination, same_file, saving_to
from featherbox_kit.outgoing import sending

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera dados fictícios em JSON ou CSV a partir de uma descrição."
    )
    parser.add_argument(
        "pedido",
        nargs="?",
        help='descrição ou ajuste; "-" lê da entrada padrão, em UTF-8. Dispensado com --esquema',
    )
    parser.add_argument(
        "--quantidade",
        type=int,
        metavar="N",
        help=f"registros a gerar, até {logic.MAX_RECORDS} (padrão: a do pedido ou do esquema)",
    )
    parser.add_argument(
        "--semente", type=int, metavar="N", help="repete um resultado (padrão: uma sorteada)"
    )
    parser.add_argument(
        "--esquema",
        metavar="ESQUEMA.json",
        help="gera a partir de um esquema salvo, sem usar a IA nem enviar nada",
    )
    parser.add_argument(
        "--salvar-esquema",
        metavar="ESQUEMA.json",
        type=Path,
        help="grava o esquema e a semente, para gerar de novo sem IA",
    )
    parser.add_argument(
        "--formato", choices=logic.FORMATS, default="json", help="formato da saída (padrão: json)"
    )
    parser.add_argument(
        "--anterior",
        metavar="DADOS.json",
        help="conjunto já gerado em JSON, que o pedido vai ajustar; "
        "só os nomes e tipos dos campos são enviados",
    )
    add_ai(parser, "o pedido e, com --anterior, só os nomes e tipos dos campos")
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _check_destinations(args: argparse.Namespace) -> None:
    """Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado."""
    outputs = {"--saida": args.saida, "--salvar-esquema": args.salvar_esquema}
    inputs = {"--anterior": args.anterior, "--esquema": args.esquema}
    for option, target in outputs.items():
        for source, name in inputs.items():
            if target is not None and name not in (None, "-") and same_file(Path(name), target):
                raise logic.FakeDataError(
                    f"{option} é o mesmo arquivo de {source}, e o arquivo de entrada não é "
                    f"trocado. Escolha outro nome em {option}; nada foi alterado."
                )
    if None not in outputs.values() and same_file(*outputs.values()):
        raise logic.FakeDataError("--saida e --salvar-esquema são o mesmo arquivo.")
    cli.check_output(args)
    if args.salvar_esquema is not None:
        check_destination(args.salvar_esquema, replace=args.substituir)


def _save_schema(args: argparse.Namespace, reply: logic.Reply, *, adjusted: bool) -> None:
    text = logic.dump_schema(reply.schema, reply.seed)
    with saving_to(args.salvar_esquema, replace=args.substituir) as partial:
        partial.write_bytes(text.encode("utf-8"))
    print(f"Esquema salvo em {args.salvar_esquema}", file=sys.stderr)
    if adjusted and not logic.repeats(reply):
        _warn(
            "este esquema sozinho não repete as colunas mantidas; para isso, use --esquema junto "
            "com o mesmo --anterior."
        )


def _warn(text: str) -> None:
    print(f"Aviso: {text}", file=sys.stderr)


def _ask(args: argparse.Namespace, client: AIClient | None, previous: list) -> logic.Reply | None:
    """Faz o pedido. Com ``--ver-envio``, só o mostra e devolve None."""
    prompt = cli.read_text("-") if args.pedido == "-" else args.pedido
    conversation = logic.Conversation(records=previous)
    request = logic.build_request(prompt, conversation, personal=not args.sem_mascara)
    shown = sending([request.messages], request.protected)
    if args.ver_envio:
        show_sending(shown)
        return None
    ready = client_or_env(client)
    confirm_sending(shown, yes=args.sim)
    reply = asyncio.run(
        logic.generate(
            ready,
            args.modelo,
            request,
            conversation,
            count=args.quantidade,
            seed=args.semente,
        )
    )
    if args.uso:
        show_usage(reply.usage, reply.model)
    if not reply.records:
        raise logic.FakeDataError(f"nenhum registro foi gerado. Resposta: {reply.message}")
    return reply


def _from_schema(args: argparse.Namespace, previous: list) -> logic.Reply:
    schema, seed = logic.load_schema(cli.read_text(args.esquema))
    seed = seed if args.semente is None else args.semente
    return logic.regenerate(schema, args.quantidade, seed, previous)


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if (args.pedido is None) == (args.esquema is None):
        parser.error("informe o pedido ou --esquema, um dos dois")
    if args.esquema is not None and args.ver_envio:
        parser.error("com --esquema nada é enviado; --ver-envio só vale para um pedido")
    if [args.pedido, args.anterior, args.esquema].count("-") > 1:
        parser.error("só um pode vir da entrada padrão: o pedido, --anterior ou --esquema")

    def action() -> None:
        if not args.ver_envio:
            _check_destinations(args)
        if args.quantidade is not None:
            logic.check_count(args.quantidade)
        if args.semente is not None:
            logic.check_seed(args.semente)
        previous = []
        if args.anterior is not None:
            previous = logic.load_records(cli.read_text(args.anterior))
        if args.esquema is not None:
            reply = _from_schema(args, previous)
        else:
            reply = _ask(args, client, previous)
        if reply is None:
            return
        print(reply.message, file=sys.stderr)
        print(f"Semente: {reply.seed}", file=sys.stderr)
        for warning in reply.warnings:
            _warn(warning)
        cli.write_output(args, logic.export(reply.records, args.formato))
        if args.salvar_esquema is not None:
            _save_schema(args, reply, adjusted=bool(previous))

    return cli.run(action, logic.FakeDataError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
