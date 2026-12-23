"""Análise de link ou e-mail suspeito pela linha de comando: ``python -m link_suspeito.cli``."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from featherbox_kit import cli

from . import logic
from .findings import unlink

_LEVELS = {1: "leve", 2: "médio", 3: "grave"}
_EPILOG = """\
Nada é aberto e nada sai do computador. O código de saída é 0 sempre que a análise termina, seja
qual for o grau: leia o resultado. 1 é falha e 2 é uso errado.

Ponha o link entre aspas simples (ou duplas, no Windows): sem elas, o terminal interpreta o "&".
Com "-" no lugar do link, ele é lido da entrada padrão.
"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Procura indícios de golpe em um link ou e-mail, sem abrir nada nem usar a "
        "internet.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("link", nargs="?", metavar="LINK", help="endereço a analisar, ou -")
    source.add_argument("--eml", metavar="ARQUIVO", help="e-mail salvo em .eml, ou -")
    parser.add_argument("--json", action="store_true", help="resultado em JSON")
    cli.add_output(parser)
    return parser


def _read(name: str, limit: int) -> bytes:
    """Lê um byte além do limite: basta para a análise recusar sem carregar um arquivo enorme."""
    if name == "-":
        return sys.stdin.buffer.read(limit + 1)
    with Path(name).open("rb") as file:
        return file.read(limit + 1)


def _bullets(title: str, items: tuple[str, ...]) -> list[str]:
    return ["", f"{title}:", *(f"  - {item}" for item in items)] if items else []


def render(result: logic.Analysis) -> str:
    """Relatório em texto puro, com http trocado por hxxp para nada virar link."""
    lines = [f"Resultado: {result.verdict}", logic.advice(result.verdict), ""]
    if result.kind == "link":
        lines.append(f"Link: {result.subject}")
        if result.domain:
            lines.append(f"Quem controla o link: {result.domain}")
    else:
        lines += [f"Assunto: {result.subject}", f"Remetente: {result.sender}"]
    if result.findings:
        lines += ["", "Indícios:"]
    for item in result.findings:
        lines.append(f"  [{_LEVELS[item.level]}] {item.title}")
        lines += [f"    {item.explanation}", f"    Encontrado: {item.evidence}"]
    if result.kind == "email":
        lines += _bullets("Links do e-mail", result.links)
        lines += _bullets("Anexos, que não foram abertos", result.attachments)
    lines += _bullets("Observações", result.warnings)
    return unlink("\n".join([*lines, "", f"Limites: {logic.LIMITS}", ""]))


def _to_json(result: logic.Analysis) -> str:
    data = dataclasses.asdict(result)
    del data["text"]  # é a própria mensagem, e não um resultado
    data |= {"advice": logic.advice(result.verdict), "limits": logic.LIMITS}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> None:
        cli.check_output(args)
        if args.eml is not None:
            result = logic.analyze_email(_read(args.eml, logic.MAX_BYTES))
        elif args.link == "-":
            result = logic.analyze_link(_read("-", 100_000).decode("utf-8-sig", "replace"))
        else:
            result = logic.analyze_link(args.link)
        cli.write_output(args, _to_json(result) if args.json else render(result))

    return cli.run(action, logic.InputError)


if __name__ == "__main__":
    raise SystemExit(main())
