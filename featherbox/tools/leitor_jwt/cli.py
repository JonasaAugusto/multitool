"""Leitura e conferência de JWT no terminal: ``python -m leitor_jwt.cli ler --help``."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from featherbox_kit import cli
from featherbox_kit.files import same_file

from . import logic
from .keys import MAX_KEY
from .logic import JwtError, Status

_WHY = (
    "O token e a chave não são aceitos como argumento: eles ficariam no histórico do terminal e "
    "na lista de processos. Salve cada um em um arquivo, ou use - para ler da entrada padrão. "
    "Nada sai do computador."
)
_TOKEN_ARGUMENT = (
    "um dos argumentos parece ser um token, que não é repetido aqui. Salve-o em um arquivo ou use "
    "- para ler da entrada padrão. O que foi digitado pode ter ficado no histórico do terminal: "
    "apague-o de lá e, se o token ainda estiver em uso, troque-o."
)
_USAGE = (
    "argumentos errados ou faltando; use --help para ver as opções. O que foi digitado não é "
    "repetido aqui, porque pode ser um segredo."
)
_TOKEN_START = re.compile(r"(?<![A-Za-z0-9_])e[wy3][A-Za-z0-9_-]{6,}")
_MISSING = "the following arguments are required"  # só cita nomes de opções, nunca valores
_STATUS_TEXT = {
    Status.VALID: "válida para esta chave",
    Status.INVALID: "INVÁLIDA",
    Status.NOT_VERIFIED: "não verificada",
}


class _Parser(argparse.ArgumentParser):
    """O argparse repete no erro o que foi digitado; aqui isso pode ser um token ou uma chave."""

    def __init__(self, **options) -> None:
        super().__init__(allow_abbrev=False, **options)

    def error(self, message: str) -> NoReturn:
        if message.startswith(_MISSING):
            self.refuse("faltam argumentos:" + message.partition(":")[2])
        self.refuse(_USAGE)

    def refuse(self, message: str) -> NoReturn:
        """Encerra com código 2 e um texto que não traz valor digitado."""
        self.print_usage(sys.stderr)
        self.exit(2, f"Erro: {message}\n")


def _looks_like_token(argument: str) -> bool:
    if re.match(r"\s*(authorization\s*:|bearer\s)", argument, re.IGNORECASE):
        return True
    for match in _TOKEN_START.finditer(argument):
        start = base64.urlsafe_b64decode(match[0][:8])  # todo cabeçalho começa por { e aspas
        if re.match(rb'\{\s*["}]', start) or re.match(rb"\{\s+$", start):
            return True
    return False


def _parser() -> _Parser:
    parser = _Parser(description="Lê um JWT e confere a assinatura dele.", epilog=_WHY)
    commands = parser.add_subparsers(dest="comando", required=True, metavar="comando")
    read = commands.add_parser(
        "ler", help="mostra o que está escrito, sem conferir a assinatura", epilog=_WHY
    )
    verify = commands.add_parser(
        "verificar",
        help="confere a assinatura com a sua chave",
        epilog=f"{_WHY} Códigos de saída: 0, só se a assinatura for válida; 1, se for inválida ou "
        "não puder ser verificada; 2, se o comando estiver errado.",
    )
    for command in (read, verify):
        command.add_argument("arquivo", help="arquivo com o token; - lê da entrada padrão")
        command.add_argument("--json", action="store_true", help="resultado em JSON")
    verify.add_argument(
        "--algoritmo",
        required=True,
        choices=logic.ALGORITHMS,
        help="o informado por quem emite o token; não há padrão, porque o cabeçalho do token pode "
        "ter sido forjado",
    )
    source = verify.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--chave",
        metavar="ARQUIVO",
        help="arquivo com a chave pública (PEM, certificado, JWK ou JWKS) ou, em HS*, o segredo",
    )
    source.add_argument(
        "--pedir-segredo",
        action="store_true",
        help="pergunta o segredo HMAC no terminal, sem mostrar",
    )
    verify.add_argument(
        "--segredo-base64", action="store_true", help="o segredo HMAC está em base64"
    )
    for command in (read, verify):
        cli.add_output(command)
    return parser


def _check_usage(parser: _Parser, args: argparse.Namespace) -> None:
    if args.comando == "ler":
        return
    if not args.algoritmo.startswith("HS") and (args.pedir_segredo or args.segredo_base64):
        parser.refuse("--pedir-segredo e --segredo-base64 só servem para HS256, HS384 e HS512.")
    if args.arquivo == "-" and args.chave == "-":
        parser.refuse("o token e a chave não podem vir os dois da entrada padrão.")
    if args.pedir_segredo and not sys.stdin.isatty():
        parser.refuse("--pedir-segredo precisa de um terminal; use --chave com um arquivo.")


def _read(name: str, limit: int, what: str) -> str:
    """Texto do arquivo ou da entrada padrão. O erro não cita o nome: pode ser um segredo."""
    amount = limit + 4  # cabem um BOM e o byte que acusa o excesso
    try:
        if name == "-":
            data = sys.stdin.buffer.read(amount)
        else:
            with Path(name).open("rb") as file:
                data = file.read(amount)
    except (OSError, ValueError):
        data = None
    if data is None:
        raise JwtError(f"Não foi possível abrir o arquivo {what}. Confira o caminho e a permissão.")
    if len(data) == amount:
        raise JwtError(f"O arquivo {what} passa do limite de {limit // 1024} KB.")
    return data.decode("utf-8-sig")


def _read_key(args: argparse.Namespace) -> str:
    if args.pedir_segredo:
        return getpass.getpass("Segredo: ")
    text = _read(args.chave, MAX_KEY, "da chave")
    # A quebra de linha final vem do editor ou do echo; não faz parte do segredo.
    return text.removesuffix("\n").removesuffix("\r")


def _section(title: str, lines: Sequence[str]) -> list[str]:
    return ["", title, *(f"  {line}" for line in lines)] if lines else []


def _show(token: str, as_json: bool) -> str:
    decoded = logic.decode(token)
    if as_json:
        # Os textos entram como estão, para não perder algarismos nem chaves repetidas.
        payload = decoded.payload_text if decoded.payload_is_json else json.dumps(decoded.payload)
        rest = {
            "assinatura": str(Status.NOT_VERIFIED),
            "prazo": decoded.time_state,
            "datas": [
                {"campo": d.name, "utc": d.utc, "local": d.local, "situacao": d.relation}
                for d in decoded.dates
            ],
            "avisos": decoded.warnings,
        }
        tail = json.dumps(rest, ensure_ascii=False)[1:]
        return logic.indent_json(f'{{"cabecalho":{decoded.header_text},"conteudo":{payload},{tail}')
    dates = [f"{d.label}: {d.utc}; aqui, {d.local}; {d.relation}" for d in decoded.dates]
    lines = [
        "Assinatura: não verificada",
        f"Prazo: {decoded.time_state}",
        *_section("Avisos", decoded.warnings),
        *_section("Datas", dates),
        *_section("Cabeçalho", decoded.header_text.split("\n")),
        *_section("Conteúdo", decoded.payload_text.split("\n")),
    ]
    return "\n".join(lines)


def _verify(token: str, args: argparse.Namespace) -> tuple[str, bool]:
    result = logic.verify(
        token, args.algoritmo, _read_key(args), secret_is_base64=args.segredo_base64
    )
    time_state = logic.decode(token).time_state
    valid = result.status is Status.VALID
    if args.json:
        data = {
            "assinatura": str(result.status),
            "algoritmo_escolhido": args.algoritmo,
            "mensagem": result.message,
            "prazo": time_state,
            "avisos": result.warnings,
        }
        return json.dumps(data, ensure_ascii=False, indent=2), valid
    lines = [
        f"Assinatura: {_STATUS_TEXT[result.status]}",
        result.message,
        f"Prazo: {time_state}",
        *_section("Avisos", result.warnings),
    ]
    return "\n".join(lines), valid


def _check_destination(args: argparse.Namespace) -> None:
    for source in (args.arquivo, getattr(args, "chave", None)):
        if args.saida and source not in (None, "-") and same_file(args.saida, Path(source)):
            raise JwtError("--saida é o arquivo do token ou da chave. Escolha outro nome.")
    cli.check_output(args)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    argv = sys.argv[1:] if argv is None else argv
    if any(map(_looks_like_token, argv)):
        parser.refuse(_TOKEN_ARGUMENT)
    args = parser.parse_args(argv)
    _check_usage(parser, args)

    def action() -> int:
        _check_destination(args)
        token = _read(args.arquivo, logic.MAX_TOKEN, "do token")
        text, good = (
            (_show(token, args.json), True) if args.comando == "ler" else _verify(token, args)
        )
        cli.write_output(args, text + "\n")
        return 0 if good else 1

    return cli.run(action, JwtError)


if __name__ == "__main__":
    raise SystemExit(main())
