"""Comparação pela linha de comando: ``python -m diff_compare.cli texto antigo.txt novo.txt``.

Aqui o código de saída 1 quer dizer "diferentes", como no ``diff``; erro é 2.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.cli_ai import deepseek_client

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

EQUAL, DIFFERENT, ERROR = 0, 1, 2
_CODES = "Código de saída, como no diff: 0 se iguais, 1 se diferentes e 2 em caso de erro."


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compara dois textos, dois JSON ou duas imagens, sem usar a internet.",
        epilog=_CODES,
    )
    modes = parser.add_subparsers(dest="modo", required=True, metavar="texto|json|imagem")

    def add(name: str, summary: str) -> argparse.ArgumentParser:
        mode = modes.add_parser(name, help=summary, description=summary, epilog=_CODES)
        mode.add_argument("a", metavar="A", help='arquivo original; "-" lê da entrada padrão')
        mode.add_argument("b", metavar="B", help='arquivo novo; "-" lê da entrada padrão')
        cli.add_output(mode)
        return mode

    text = add("texto", "compara linha a linha e gera um diff unificado")
    text.add_argument("--ignorar-espacos", action="store_true", help="ignora espaços extras")
    text.add_argument(
        "--ignorar-maiusculas", action="store_true", help="não distingue maiúsculas de minúsculas"
    )
    data = add("json", "compara a estrutura e gera um relatório JSON das mudanças")
    data.add_argument(
        "--ignorar-ordem", action="store_true", help="ignora a ordem dos itens em listas"
    )
    image = add("imagem", "compara pixel a pixel e gera um PNG com as diferenças em rosa")
    image.add_argument(
        "--tolerancia",
        type=int,
        default=0,
        help="diferença por canal que ainda conta como igual, de 0 a 254 (padrão: 0)",
    )
    return parser


def _text(args: argparse.Namespace, a: Path, b: Path) -> tuple[bool, str]:
    left, right = logic.read_text(a), logic.read_text(b)
    result = logic.text_diff(
        left, right, ignore_space=args.ignorar_espacos, ignore_case=args.ignorar_maiusculas
    )
    # text_diff compara as linhas sem o fim delas; aqui CRLF e LF são diferentes, como no diff.
    if args.ignorar_espacos:
        equal = result.equal
    elif args.ignorar_maiusculas:
        equal = left.casefold() == right.casefold()
    else:
        equal = left == right
    if result.only_line_endings and not equal:
        print("Os textos diferem apenas nas quebras de linha.", file=sys.stderr)
    return equal, "" if equal else logic.unified(left, right, args.a, args.b)


def _json(args: argparse.Namespace, a: Path, b: Path) -> tuple[bool, str]:
    changes = logic.json_diff(
        logic.read_text(a), logic.read_text(b), ignore_order=args.ignorar_ordem
    )
    try:
        return not changes, logic.json_report(changes)
    except RecursionError as error:
        raise logic.DiffError("JSON aninhado demais para o relatório.") from error


def _image(args: argparse.Namespace, a: Path, b: Path) -> tuple[bool, bytes]:
    result = logic.image_diff(a, b, tolerance=args.tolerancia)
    summary = f"{result.changed} pixel(s) diferentes ({result.percent:.2f}%)."
    if result.size_left != result.size_right:
        sizes = ["x".join(map(str, size)) for size in (result.size_left, result.size_right)]
        summary += f" Tamanhos diferentes: {sizes[0]} e {sizes[1]}."
    print(summary, file=sys.stderr)
    return result.equal, result.diff_png


_MODES = {"texto": _text, "json": _json, "imagem": _image}


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.a == args.b == "-":
        parser.error('só um dos dois pode ser "-"')
    if args.modo == "imagem" and args.saida is None and sys.stdout.isatty():
        parser.error("PNG não pode ser mostrado no terminal; use --saida diferencas.png")
    equal = True

    def action() -> None:
        nonlocal equal
        cli.check_output(args)
        with tempfile.TemporaryDirectory(prefix="diff_compare-") as folder:
            # A lógica lê arquivos, com os limites dela: a entrada padrão vira um.
            piped = Path(folder) / "entrada"
            if "-" in (args.a, args.b):
                piped.write_bytes(cli.read_bytes("-"))
            a, b = (piped if name == "-" else Path(name) for name in (args.a, args.b))
            equal, report = _MODES[args.modo](args, a, b)
        cli.write_output(args, report)

    if cli.run(action, logic.DiffError):
        return ERROR
    return EQUAL if equal else DIFFERENT


if __name__ == "__main__":
    raise SystemExit(main())
