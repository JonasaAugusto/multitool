"""QR de Wi-Fi, contato e PIX no terminal: ``python -m qr_batch.cli pix --help``."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from featherbox_kit import cli

from . import logic, payloads

_TITLES = {"wifi": "rede Wi-Fi", "vcard": "contato (vCard)", "pix": "PIX (BR Code estático)"}
_HELP = {
    "ssid": "nome da rede",
    "telefone": "como em +55 11 90000-0000",
    "endereco": "endereço",
    "nota": "observação",
    "chave": "chave PIX",
    "cidade": "até 15 letras",
    "valor": "como em 25,90; sem ele, quem paga digita",
    "txid": "identificador: até 25 letras e números",
    "descricao": "descrição",
}
# Têm opção própria ou, no caso do nome do arquivo, só servem ao lote.
_SPECIAL = ("senha", "seguranca", "oculta", "tipo_chave", "arquivo")


def _add_format(parser: argparse.ArgumentParser, formats: tuple[str, ...], default: str) -> None:
    parser.add_argument("--formato", choices=formats, help=f"padrão: {default}")
    parser.add_argument(
        "--correcao",
        choices=("l", "m", "q", "h"),
        default="m",
        help="correção de erro, da menor para a maior (padrão: m)",
    )
    parser.add_argument("--tamanho", type=int, default=10, help="pixels por módulo (padrão: 10)")


def _add_kind(commands: argparse._SubParsersAction, kind: str) -> None:
    parser = commands.add_parser(kind, help=f"um QR Code de {_TITLES[kind]}", allow_abbrev=False)
    columns, required = logic.COLUMNS[kind]
    for column in columns:
        if column not in _SPECIAL:
            parser.add_argument(
                f"--{column}", required=column in required, default="", help=_HELP.get(column)
            )
    formats: tuple[str, ...] = logic.FORMATS
    if kind == "wifi":
        parser.add_argument(
            "--seguranca",
            choices=payloads.SECURITY,
            default="WPA",
            help="WPA vale também para WPA2 e WPA3; nopass é rede aberta (padrão: WPA)",
        )
        parser.add_argument("--oculta", action="store_true", help="a rede não aparece na lista")
        password = parser.add_mutually_exclusive_group()
        password.add_argument(
            "--pedir-senha",
            action="store_true",
            help="pergunta a senha no terminal, sem mostrar; ela não é aceita como argumento",
        )
        password.add_argument(
            "--senha-da-entrada",
            action="store_true",
            help="lê a senha da entrada padrão, em UTF-8",
        )
    if kind == "pix":
        parser.add_argument("--tipo-chave", choices=payloads.PIX_KEY_TYPES, default="auto")
        formats = (*formats, "texto")
    _add_format(parser, formats, "o da extensão de --saida, ou png")
    cli.add_output(parser)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera QR Codes de Wi-Fi, contato e PIX, sem usar a internet."
    )
    commands = parser.add_subparsers(dest="comando", required=True, metavar="comando")
    for kind in logic.KINDS:
        _add_kind(commands, kind)
    batch = commands.add_parser("lote", help="um ZIP com um QR Code por linha de um CSV")
    batch.add_argument("tipo", choices=logic.KINDS)
    batch.add_argument("csv", type=Path, help="veja as colunas com o comando modelo")
    _add_format(batch, logic.FORMATS, "png")
    cli.add_output(batch)
    template = commands.add_parser("modelo", help="um CSV de exemplo, com dados fictícios")
    template.add_argument("tipo", choices=logic.KINDS)
    cli.add_output(template)
    return parser


def _check_password_source(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.seguranca != "nopass" and not (args.pedir_senha or args.senha_da_entrada):
        parser.error(
            "informe a senha com --pedir-senha ou --senha-da-entrada; "
            "se a rede é aberta, use --seguranca nopass"
        )
    if args.pedir_senha and not sys.stdin.isatty():
        parser.error("--pedir-senha precisa de um terminal; use --senha-da-entrada")
    if args.senha_da_entrada and sys.stdin.isatty():
        parser.error("no terminal a senha apareceria na tela; use --pedir-senha")


def _read_password(args: argparse.Namespace) -> str:
    if args.pedir_senha:
        return getpass.getpass("Senha da rede: ")
    if args.senha_da_entrada:
        # A quebra de linha final vem do terminal ou do echo; não faz parte da senha.
        text = cli.read_bytes("-").decode("utf-8-sig")
        return text.removesuffix("\n").removesuffix("\r")
    return ""


def _format(args: argparse.Namespace) -> str:
    is_svg = args.saida is not None and args.saida.suffix.lower() == ".svg"
    return args.formato or ("svg" if is_svg else "png")


def _one(args: argparse.Namespace) -> None:
    cli.check_output(args)
    kind = args.comando
    values = {c: getattr(args, c) for c in logic.COLUMNS[kind][0] if hasattr(args, c)}
    if kind == "wifi":
        values |= {"senha": _read_password(args), "oculta": "sim" if args.oculta else "nao"}
    payload = logic.build(kind, values)
    fmt = _format(args)
    if fmt == "texto":
        cli.write_output(args, payload)
    else:
        cli.write_output(args, logic.render(payload, fmt, error=args.correcao, scale=args.tamanho))
    if kind == "pix":
        print(
            "Antes de divulgar, leia o código no app do banco e confira recebedor e valor.",
            file=sys.stderr,
        )


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())


def _batch(args: argparse.Namespace) -> int:
    if args.saida is not None:
        if _same_file(args.saida, args.csv):
            raise logic.PayloadError(
                f"{args.saida} é o CSV de origem, que nunca é alterado. "
                "Escolha outro nome em --saida."
            )
        cli.check_output(args)
    rows = logic.read_csv(args.csv, args.tipo)
    fmt = args.formato or "png"
    result = logic.batch(args.tipo, rows, fmt, error=args.correcao, scale=args.tamanho)
    for error in result.errors:
        print(f"Aviso: {error}", file=sys.stderr)
    if not result.count:
        return cli.fail("nenhum código foi gerado.")
    cli.write_output(args, result.data)
    print(f"{result.count} código(s) gerado(s).", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.comando == "wifi":
        _check_password_source(parser, args)
    to_terminal = args.saida is None and sys.stdout.isatty()

    def action() -> int | None:
        if args.comando == "modelo":
            return cli.write_output(args, logic.template(args.tipo))
        return _batch(args) if args.comando == "lote" else _one(args)

    if to_terminal and args.comando == "lote":
        parser.error("o ZIP não pode ser mostrado no terminal; use --saida qrs.zip")
    if to_terminal and args.comando in logic.KINDS and _format(args) == "png":
        parser.error("PNG não pode ser mostrado no terminal; use --saida qr.png")
    return cli.run(action, logic.PayloadError)


if __name__ == "__main__":
    raise SystemExit(main())
