"""Metadados pela linha de comando: ``python -m file_metadata.cli foto.jpg --json``."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from featherbox_kit import cli

from . import logic

PASSWORD_VARIABLE = "PDF_SENHA"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mostra os metadados de fotos, PDFs e áudios, sem usar a internet. Os "
        "arquivos nunca são alterados."
    )
    parser.add_argument("arquivos", nargs="+", type=Path, help="fotos, PDFs ou áudios")
    parser.add_argument("--json", action="store_true", help="saída em JSON, em vez de texto")
    parser.add_argument(
        "--pedir-senha",
        action="store_true",
        help="pergunta no terminal, sem mostrar, a senha de cada PDF protegido. Sem ela, vale a "
        f"variável de ambiente {PASSWORD_VARIABLE}; senha não é aceita como argumento",
    )
    cli.add_output(parser)
    return parser


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())


def _check_destination(args: argparse.Namespace) -> None:
    if args.saida is None:
        return
    if any(_same_file(args.saida, path) for path in args.arquivos):
        raise logic.MetadataError(
            f"{args.saida} é um dos arquivos lidos, que nunca são alterados. "
            "Escolha outro nome em --saida."
        )
    cli.check_output(args)


def _extract(path: Path, ask: bool) -> logic.Report:
    """Tenta sem senha, depois com a do ambiente e só então pergunta."""
    try:
        return logic.extract(path)
    except logic.PasswordError:
        password = os.environ.get(PASSWORD_VARIABLE, "")
    try:
        if password:
            return logic.extract(path, password)
    except logic.PasswordError:
        if not ask:
            raise
    if ask:
        return logic.extract(path, getpass.getpass(f"Senha de {path.name}: "))
    raise logic.PasswordError(
        f"PDF protegido: use --pedir-senha ou a variável de ambiente {PASSWORD_VARIABLE}."
    )


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.pedir_senha and not sys.stdin.isatty():
        parser.error(f"--pedir-senha precisa de um terminal; use a variável {PASSWORD_VARIABLE}")

    def action() -> int:
        _check_destination(args)
        reports = []
        for path in args.arquivos:
            try:
                reports.append(_extract(path, args.pedir_senha))
            except logic.MetadataError as error:
                print(f"Aviso: {path.name}: {error}", file=sys.stderr)
        if not reports:
            return cli.fail("nenhum arquivo pôde ser lido.")
        cli.write_output(args, logic.export_json(reports) if args.json else logic.as_text(reports))
        return 0

    return cli.run(action, logic.MetadataError)


if __name__ == "__main__":
    raise SystemExit(main())
