"""Conversor no terminal: ``python -m conversor_dados.cli converter a.json --para yaml``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import same_file

from . import logic

_DELIMITERS = ("auto", ",", ";", "tab", "|")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Converte JSON, YAML, TOML, CSV e XML, sem usar a internet, e avisa o que muda."
    )
    commands = parser.add_subparsers(dest="comando", required=True, metavar="comando")
    convert = commands.add_parser(
        "converter",
        help="converte um arquivo",
        description="Se alguma informação se perde, nada é gerado sem --aceitar-perdas.",
        allow_abbrev=False,
    )
    convert.add_argument("arquivo", help='arquivo a converter; "-" lê da entrada padrão')
    convert.add_argument(
        "--de", choices=logic.FORMATS, help="formato da entrada; padrão: o da extensão"
    )
    convert.add_argument(
        "--para",
        choices=logic.FORMATS,
        help="formato do resultado; padrão: o da extensão de --saida",
    )
    convert.add_argument(
        "--repetidas",
        choices=("recusar", "ultima"),
        default="recusar",
        help="chave repetida em JSON ou YAML: recusa ou fica com o último valor (padrão: recusar)",
    )
    convert.add_argument(
        "--reconhecer-tipos",
        action="store_true",
        help="em CSV e XML, lê números e verdadeiro/falso em vez de só texto",
    )
    convert.add_argument(
        "--separador",
        choices=_DELIMITERS,
        default="auto",
        help='separador do CSV, na entrada e no resultado (padrão: detecta ao ler e escreve ",")',
    )
    convert.add_argument(
        "--separador-saida",
        choices=_DELIMITERS[1:],
        help="de CSV para CSV, troca o separador do resultado",
    )
    convert.add_argument(
        "--nulos",
        choices=("omitir", "vazio"),
        default="omitir",
        help="nulo no TOML, que não tem esse valor: tira a chave ou deixa texto vazio "
        "(padrão: omitir)",
    )
    convert.add_argument(
        "--aceitar-perdas",
        action="store_true",
        help="gera o resultado mesmo que alguma informação se perca",
    )
    cli.add_output(convert)
    return parser


def _convert(args: argparse.Namespace, target: str) -> int:
    is_stdin = args.arquivo == "-"
    if args.saida is not None:
        if not is_stdin and same_file(args.saida, Path(args.arquivo)):
            raise logic.DataError(
                f"{args.saida} é o arquivo de origem, que nunca é alterado. "
                "Escolha outro nome em --saida."
            )
        cli.check_output(args)
    data = cli.read_bytes("-") if is_stdin else logic.read_file(Path(args.arquivo))
    source = args.de or logic.detect_format("" if is_stdin else args.arquivo, data)
    written = args.separador_saida or args.separador
    result = logic.convert(
        data,
        source,
        target,
        logic.ReadOptions(args.repetidas, args.reconhecer_tipos, args.separador),
        logic.WriteOptions(delimiter="," if written == "auto" else written, nulls=args.nulos),
    )
    for notice in result.notices:  # as perdas vêm primeiro
        print(logic.describe(notice), file=sys.stderr)
    if result.has_loss and not args.aceitar_perdas:
        return cli.fail(
            "nada foi gerado, porque parte da informação se perderia. "
            "Se a lista acima não faz falta, repita com --aceitar-perdas."
        )
    cli.write_output(args, result.text)  # em bytes: o "\r\n" do CSV não muda
    return 0


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    target = args.para or (args.saida and logic.guess_format(args.saida.name))
    if not target:
        parser.error("informe o formato do resultado com --para")
    return cli.run(lambda: _convert(args, target), logic.DataError)


if __name__ == "__main__":
    raise SystemExit(main())
