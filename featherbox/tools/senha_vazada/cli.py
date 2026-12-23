"""Consulta de senha vazada pela linha de comando: ``python -m senha_vazada.cli``."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
import warnings
from typing import NoReturn

from featherbox_kit import cli

from . import logic

FOUND_CODE = 3
_EPILOG = """\
O que sai do computador: só os 5 primeiros caracteres do hash SHA-1 da senha, para
api.pwnedpasswords.com. A senha e o hash completo nunca são enviados; a comparação é feita aqui.

A senha não é aceita como argumento nem por variável de ambiente: argumentos ficam no histórico do
terminal e, como as variáveis, podem ser lidos por outros programas.

Códigos de saída: 0 não encontrada, 1 não verificada ou falha, 2 uso errado, 3 vazada.
"""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """A mensagem original repete o argumento recusado, que pode ser a senha."""
        self.print_usage(sys.stderr)
        self.exit(
            2,
            "Erro: opção ou argumento não reconhecido. A senha não é aceita como argumento; se "
            "você a digitou aqui, apague-a do histórico do terminal.\n",
        )


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        description="Diz se uma senha apareceu em vazamentos conhecidos, sem enviá-la. Ela é "
        "pedida no terminal e não aparece enquanto você digita.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--entrada-padrao",
        action="store_true",
        help="lê a senha da primeira linha da entrada padrão, em UTF-8, para uso em scripts",
    )
    return parser


def _ask() -> str:
    with warnings.catch_warnings():
        # Sem como esconder a digitação, o getpass só avisa e mostra a senha; aqui ele para.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass("Senha: ")
        except getpass.GetPassWarning:
            raise logic.InputError("este terminal não permite digitar sem mostrar.") from None
    # O terminal do Windows entrega um emoji em duas metades; aqui elas voltam a ser um caractere.
    return password.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def _read_line() -> str:
    line = sys.stdin.buffer.readline()
    return line.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8-sig")


def _describe(result: logic.Result) -> str:
    if result.state is logic.State.FOUND:
        times = "vez" if result.count == 1 else "vezes"
        detail = f"apareceu {result.count} {times} em vazamentos. Não use esta senha."
    elif result.state is logic.State.NOT_FOUND:
        detail = "não está nesta base; isso não garante que seja boa."
    else:
        detail = f"{result.reason} Isso não quer dizer que a senha seja segura."
    return f"{result.state}: {detail}"


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.entrada_padrao and not sys.stdin.isatty():
        parser.exit(2, "Erro: sem um terminal para pedir a senha, use --entrada-padrao.\n")

    def action() -> int:
        password = _read_line() if args.entrada_padrao else _ask()
        result = asyncio.run(logic.check(password))
        print(_describe(result))
        return {logic.State.FOUND: FOUND_CODE, logic.State.NOT_FOUND: 0}.get(result.state, 1)

    return cli.run(action, logic.InputError)


if __name__ == "__main__":
    raise SystemExit(main())
