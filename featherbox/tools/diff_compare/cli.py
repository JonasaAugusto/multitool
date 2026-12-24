"""Comparação pela linha de comando: ``python -m diff_compare.cli texto antigo.txt novo.txt``.

Aqui o código de saída 1 quer dizer "diferentes", como no ``diff``; erro é 2. A exceção é
``explicar``, o único modo que usa a internet: 0 certo, 1 falha e 2 uso errado.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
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

from . import explain, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

EQUAL, DIFFERENT, ERROR = 0, 1, 2
_CODES = "Código de saída, como no diff: 0 se iguais, 1 se diferentes e 2 em caso de erro."

_AI_CODES = (
    "Código de saída: 0 se deu certo, 1 em caso de falha ou de explicação incompleta e 2 se o uso "
    "estiver errado."
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compara dois textos, dois JSON ou duas imagens. A comparação é local; só "
        "o modo explicar, opcional, envia o diff à IA.",
        epilog=_CODES,
    )
    modes = parser.add_subparsers(dest="modo", required=True, metavar="texto|json|imagem|explicar")

    def add(name: str, summary: str, codes: str = _CODES) -> argparse.ArgumentParser:
        mode = modes.add_parser(name, help=summary, description=summary, epilog=codes)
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
    ai = add("explicar", "explica com IA o diff de dois textos e sugere o commit", _AI_CODES)
    ai.add_argument(
        "--so-commit",
        action="store_true",
        help="escreve só a mensagem de commit sugerida; nenhum commit é feito",
    )
    add_ai(ai, "o diff e os nomes A e B, sem os nomes dos arquivos,")
    add_preview(ai)
    add_confirmation(ai)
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


def _explain(
    args: argparse.Namespace, a: Path, b: Path, client: AIClient | None
) -> tuple[str | None, int]:
    """(relatório ou mensagem de commit, código). ``None`` se foi só a prévia; 1 se incompleto."""
    left, right = logic.read_text(a), logic.read_text(b)
    request = explain.prepare(
        logic.unified(left, right), personal=not args.sem_mascara, sources=(left, right)
    )
    if args.ver_envio:
        _warn(request.warnings)
        show_sending(request.sending())
        return None, 0
    ready = client_or_env(client)
    if not args.sim:
        _warn(request.warnings)  # segredos achados: antes de a pessoa decidir
    confirm_sending(request.sending(), yes=args.sim)
    try:
        result = asyncio.run(explain.explain(ready, args.modelo, request))
    except KeyboardInterrupt:
        if not request.received.answers:
            raise
        print("Cancelado: sai só o que já tinha chegado.", file=sys.stderr)
        result = explain.assemble(request)
    _warn(result.warnings)
    if args.uso:
        show_usage(result.usage, result.model)
    if not args.so_commit:
        if result.complete:
            return explain.render(result) + "\n", 0
        return explain.render(result) + "\n", cli.fail("explicação incompleta.")
    if not result.commit:
        raise logic.DiffError("Não há mensagem de commit para escrever: veja os avisos.")
    return result.commit + "\n", 0


def _warn(warnings: tuple[str, ...]) -> None:
    if warnings:
        print("Confira:", *(f"- {item}" for item in warnings), sep="\n", file=sys.stderr)


_MODES = {"texto": _text, "json": _json, "imagem": _image}


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.a == args.b == "-":
        parser.error('só um dos dois pode ser "-"')
    if args.modo == "imagem" and args.saida is None and sys.stdout.isatty():
        parser.error("PNG não pode ser mostrado no terminal; use --saida diferencas.png")
    equal = True
    explaining = args.modo == "explicar"

    def action() -> int:
        nonlocal equal
        code = 0
        if not (explaining and args.ver_envio):
            cli.check_output(args)  # antes do envio, para não pagar por algo que não se grava
        with tempfile.TemporaryDirectory(prefix="diff_compare-") as folder:
            # A lógica lê arquivos, com os limites dela: a entrada padrão vira um.
            piped = Path(folder) / "entrada"
            if "-" in (args.a, args.b):
                piped.write_bytes(cli.read_bytes("-"))
            a, b = (piped if name == "-" else Path(name) for name in (args.a, args.b))
            if explaining:
                report, code = _explain(args, a, b, client)
            else:
                equal, report = _MODES[args.modo](args, a, b)
        if report is not None:
            cli.write_output(args, report)
        return code

    if failed := cli.run(action, logic.DiffError, AIError):
        return failed if explaining else ERROR
    return EQUAL if equal else DIFFERENT


if __name__ == "__main__":
    raise SystemExit(main())
