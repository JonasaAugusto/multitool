"""Diagrama pela linha de comando: ``python -m project_diagram.cli pasta meu-projeto``."""

from __future__ import annotations

import argparse
import asyncio
import sys
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_preview,
    client_or_env,
    deepseek_client,
    show_sending,
    show_usage,
)

from . import arrange, logic, scan

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_FORMATS = ("mmd", "md")
_Result = tuple[logic.Graph, str]  # o diagrama e os avisos para o Markdown
SLOW_SECONDS = 5.0
_IMAGES = ("png", "svg")
_NO_IMAGE = "PNG e SVG são desenhados pela tela; aqui, use mmd (Mermaid) ou md (Markdown)"


def _format(value: str) -> str:
    if value.lower() in _IMAGES:
        raise argparse.ArgumentTypeError(_NO_IMAGE)
    if value not in _FORMATS:
        raise argparse.ArgumentTypeError(f"formato desconhecido: {value}; use mmd ou md")
    return value


def _add_yes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sim",
        action="store_true",
        help="envia sem mostrar a prévia nem perguntar; para uso em scripts",
    )


def _confirm(args: argparse.Namespace, request: logic.Request) -> None:
    """Mostra no stderr o texto exato e só volta se a pessoa disser sim."""
    if args.sim:
        return
    if not sys.stdin.isatty():
        raise logic.DiagramError(
            "não há quem confirme o envio, e nada foi enviado. Confira com --ver-envio e use --sim."
        )
    sending = request.sending()
    masked = ", ".join(f"{kind} {count}" for kind, count in sending.masked.items()) or "nenhum"
    print(
        f"Texto que será enviado:\n{sending.text}\n\nMascarados: {masked}. Nomes de pessoas e "
        "endereços não são reconhecidos: confira.\n"
        f"Tokens de entrada: cerca de {sending.tokens} (estimativa); a resposta é cobrada à parte. "
        "As instruções enviadas junto aparecem com --ver-envio.\n"
        "Enviar à DeepSeek? [s/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    if sys.stdin.readline().strip().lower() not in ("s", "sim"):
        raise logic.DiagramError("envio não confirmado; nada foi enviado.")


def _add_result(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--formato",
        type=_format,
        default="mmd",
        metavar="{mmd,md}",
        help="mmd é só o Mermaid; md é Markdown com o Mermaid dentro (padrão: mmd)",
    )
    cli.add_output(parser)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera um diagrama Mermaid de uma pasta ou de uma descrição em texto.",
        epilog='"pasta" roda só neste computador; "pasta-ia" envia os nomes, e "descricao", '
        "o texto, à DeepSeek. Com --ver-envio, nada é enviado.",
    )
    modes = parser.add_subparsers(dest="modo", required=True, metavar="{pasta,pasta-ia,descricao}")

    folder = modes.add_parser(
        "pasta",
        help="lê os nomes das pastas e dos arquivos, sem IA",
        description="Desenha a estrutura de uma pasta, sem IA e sem rede. Só nomes são lidos, "
        "além do conteúdo dos .gitignore; arquivos .env e de chaves ficam de fora.",
    )
    folder.add_argument("caminho", type=Path, help="pasta do projeto")
    folder.add_argument(
        "--direcao",
        choices=logic.DIRECTIONS,
        default="LR",
        help="LR: da esquerda para a direita; TD: de cima para baixo (padrão: LR)",
    )
    folder.add_argument(
        "--profundidade", type=int, default=3, metavar="N", help="níveis de pastas (padrão: 3)"
    )
    folder.add_argument(
        "--limite", type=int, default=120, metavar="N", help="máximo de itens (padrão: 120)"
    )
    folder.add_argument(
        "--ignorar", default="", metavar="PADROES", help='padrões extras: "docs/, *.png"'
    )
    folder.add_argument("--sem-arquivos", action="store_true", help="mostra só as pastas")
    folder.add_argument("--sem-gitignore", action="store_true", help="não aplica os .gitignore")
    _add_result(folder)

    names = modes.add_parser(
        "pasta-ia",
        help="envia os nomes das pastas e dos arquivos à IA",
        description="Pede à IA o diagrama de arquitetura a partir dos nomes de uma pasta e confere "
        "cada nome da resposta. O conteúdo dos arquivos, o nome da pasta e o caminho dela não são "
        "enviados; o .gitignore vale sempre, e arquivos .env e de chaves ficam de fora.",
    )
    names.add_argument("caminho", type=Path, help="pasta do projeto")
    names.add_argument(
        "--sem",
        action="append",
        default=[],
        metavar="NOME",
        help="não envia este nome, como aparece em --ver-envio, nem o que há dentro; pode repetir",
    )
    names.add_argument(
        "--direcao", choices=logic.DIRECTIONS, default="", help="TD ou LR (padrão: a IA escolhe)"
    )
    names.add_argument(
        "--profundidade", type=int, default=3, metavar="N", help="níveis de pastas (padrão: 3)"
    )
    names.add_argument(
        "--ignorar", default="", metavar="PADROES", help='padrões extras: "docs/, *.png"'
    )
    names.add_argument("--sem-arquivos", action="store_true", help="envia só os nomes das pastas")
    add_ai(names, "os nomes das pastas e dos arquivos")
    add_preview(names)
    _add_yes(names)
    _add_result(names)

    text = modes.add_parser(
        "descricao",
        help="envia uma descrição em texto à IA",
        description="Pede à IA o diagrama de um projeto descrito em texto.",
    )
    text.add_argument("arquivo", help='descrição em UTF-8; "-" lê da entrada padrão')
    text.add_argument(
        "--direcao", choices=logic.DIRECTIONS, default="", help="TD ou LR (padrão: a IA escolhe)"
    )
    add_ai(text, "os textos da descrição")
    add_preview(text)
    _add_yes(text)
    _add_result(text)
    return parser


@contextmanager
def _slow_notice() -> Iterator[None]:
    """Avisa se a leitura demorar, mesmo parada à espera do disco ou da rede."""
    text = "A leitura está demorando (pasta grande, de rede ou na nuvem). Ctrl+C cancela."
    timer = threading.Timer(SLOW_SECONDS, print, (text,), {"file": sys.stderr, "flush": True})
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _from_folder(args: argparse.Namespace) -> logic.Graph:
    with _slow_notice():
        result = scan.scan(
            args.caminho,
            max_depth=args.profundidade,
            max_nodes=args.limite,
            include_files=not args.sem_arquivos,
            use_gitignore=not args.sem_gitignore,
            extra=args.ignorar,
            direction=args.direcao,
        )
    print(f"{result.folders} pasta(s) e {result.files} arquivo(s).", file=sys.stderr)
    _warn(result.warnings)
    if result.truncated:
        print(
            "Aviso: limite de itens atingido; o diagrama está incompleto. Aumente --limite.",
            file=sys.stderr,
        )
    return result.graph


def _warn(warnings: Iterable[str]) -> None:
    for warning in warnings:
        print(f"Aviso: {warning}", file=sys.stderr, flush=True)


def _from_names(args: argparse.Namespace, client: AIClient | None) -> _Result | None:
    with _slow_notice():
        result = arrange.read(
            args.caminho, depth=args.profundidade, files=not args.sem_arquivos, extra=args.ignorar
        )
    listing = arrange.listing(result, args.sem)
    request = arrange.prepare(listing, personal=not args.sem_mascara)
    if args.ver_envio:
        _warn(listing.warnings)
        show_sending(request.sending())
        return None
    client = client_or_env(client)  # sem chave, nem pergunta
    _warn(listing.warnings)
    _confirm(args, request)
    answer = asyncio.run(arrange.arrange(client, args.modelo, request, args.direcao))
    if args.uso:
        show_usage(answer.usage, answer.model)
    _warn(answer.warnings)
    details = arrange.report(answer)
    print(details, end="", file=sys.stderr)
    return answer.graph, logic.notes_text(answer.warnings, details)


def _from_text(args: argparse.Namespace, client: AIClient | None) -> _Result | None:
    request = logic.prepare(cli.read_text(args.arquivo), personal=not args.sem_mascara)
    if args.ver_envio:
        show_sending(request.sending())
        return None
    client = client_or_env(client)  # sem chave, nem pergunta
    _confirm(args, request)
    answer = asyncio.run(logic.describe(client, args.modelo, request, args.direcao))
    if args.uso:
        show_usage(answer.usage, answer.model)
    _warn(answer.warnings)
    return answer.graph, logic.notes_text(answer.warnings)


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.saida is not None and args.saida.suffix.lower().lstrip(".") in _IMAGES:
        parser.error(f"--saida {args.saida.name}: {_NO_IMAGE}")

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        if not getattr(args, "ver_envio", False):
            cli.check_output(args)
        if args.modo == "pasta":
            result: _Result | None = (_from_folder(args), "")
        elif args.modo == "pasta-ia":
            result = _from_names(args, client)
        else:
            result = _from_text(args, client)
        if result is None:  # só a prévia
            return
        graph, notes = result
        markdown = args.formato == "md"
        cli.write_output(
            args, logic.to_markdown(graph, notes=notes) if markdown else logic.to_mermaid(graph)
        )

    return cli.run(action, logic.DiagramError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
