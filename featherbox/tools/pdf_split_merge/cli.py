"""PDFs no terminal: ``python -m pdf_split_merge.cli juntar a.pdf b.pdf --saida ab.pdf``."""

from __future__ import annotations

import argparse
import getpass
import io
import os
import sys
import zipfile
from pathlib import Path

from featherbox_kit import cli

from . import logic

PASSWORD_VARIABLE = "PDF_SENHA"
_WITH_RANGES = ("intervalos", "extrair")


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--pedir-senha",
        action="store_true",
        help="pergunta no terminal, sem mostrar, a senha de cada PDF protegido. Sem ela, vale a "
        f"variável de ambiente {PASSWORD_VARIABLE}; senha não é aceita como argumento",
    )
    cli.add_output(parser)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Junta e divide PDFs, sem usar a internet. Os originais nunca são alterados, "
        "e o resultado não tem senha."
    )
    commands = parser.add_subparsers(dest="comando", required=True, metavar="juntar|dividir")
    merge = commands.add_parser("juntar", help="une vários PDFs num só, na ordem informada")
    merge.add_argument("arquivos", nargs="+", type=Path, help="dois ou mais PDFs")
    _add_common(merge)
    split = commands.add_parser("dividir", help="separa as páginas; mais de um arquivo sai num ZIP")
    split.add_argument("arquivo", type=Path)
    split.add_argument(
        "--modo",
        choices=logic.SPLIT_MODES,
        default="paginas",
        help="paginas: uma por arquivo (padrão); intervalos: um arquivo por intervalo; extrair: "
        "as páginas pedidas num único PDF; blocos: um arquivo a cada N páginas",
    )
    split.add_argument(
        "--paginas",
        metavar="LISTA",
        help="para intervalos e extrair, como em 1-3,5,8- (use --paginas=-4 para começar com -)",
    )
    split.add_argument("--bloco", type=int, metavar="N", help="páginas por bloco (padrão: 2)")
    _add_common(split)
    return parser


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())


def _check_destination(args: argparse.Namespace, originals: list[Path]) -> None:
    if args.saida is None:
        return
    if any(_same_file(args.saida, path) for path in originals):
        raise logic.PdfError(
            f"{args.saida} é um dos PDFs de origem, que nunca são alterados. "
            "Escolha outro nome em --saida."
        )
    cli.check_output(args)


def _inspect(path: Path, ask: bool) -> logic.PdfSource:
    """Tenta sem senha, depois com a do ambiente e só então pergunta."""
    try:
        return logic.inspect(path)
    except logic.PasswordError:
        password = os.environ.get(PASSWORD_VARIABLE, "")
    try:
        if password:
            return logic.inspect(path, password)
    except logic.PasswordError:
        if not ask:
            raise
    if ask:
        return logic.inspect(path, getpass.getpass(f"Senha de {path.name}: "))
    raise logic.PasswordError(
        f"{path.name}: protegido por senha; use --pedir-senha ou a variável de ambiente "
        f"{PASSWORD_VARIABLE}."
    )


def _merge(args: argparse.Namespace) -> logic.Output:
    _check_destination(args, args.arquivos)
    return logic.merge([_inspect(path, args.pedir_senha) for path in args.arquivos])


def _split(args: argparse.Namespace) -> logic.Output:
    _check_destination(args, [args.arquivo])
    source = _inspect(args.arquivo, args.pedir_senha)
    ranges, block = args.paginas or "", 2 if args.bloco is None else args.bloco
    wants_zip = args.saida is not None and args.saida.suffix.lower() == ".zip"
    files = len(logic.plan(source.pages, args.modo, ranges, block))
    if files > 1 and args.saida is not None and not wants_zip:
        raise logic.PdfError(
            f"a divisão gera {files} arquivos, num ZIP; use --saida com a extensão .zip."
        )
    output = logic.split(source, args.modo, ranges, block)
    if files == 1 and wants_zip:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(output.name, output.data)
        return logic.Output(args.saida.name, buffer.getvalue(), output.files, output.pages)
    return output


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.comando == "dividir":
        if (args.paginas is not None) != (args.modo in _WITH_RANGES):
            parser.error(
                "--modo intervalos e --modo extrair exigem --paginas, que não vale nos outros"
            )
        if args.bloco is not None and args.modo != "blocos":
            parser.error("--bloco só vale com --modo blocos")
    if args.pedir_senha and not sys.stdin.isatty():
        parser.error(f"--pedir-senha precisa de um terminal; use a variável {PASSWORD_VARIABLE}")
    if args.saida is None and sys.stdout.isatty():
        parser.error("o resultado não pode ser mostrado no terminal; use --saida")

    def action() -> None:
        output = _merge(args) if args.comando == "juntar" else _split(args)
        cli.write_output(args, output.data)
        print(f"{output.files} arquivo(s), {output.pages} página(s).", file=sys.stderr)

    return cli.run(action, logic.PdfError)


if __name__ == "__main__":
    raise SystemExit(main())
