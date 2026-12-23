"""Diagrama pela linha de comando: ``python -m project_diagram.cli pasta meu-projeto``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import logic, scan

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_WRITERS = {"mmd": logic.to_mermaid, "md": logic.to_markdown}
_IMAGES = ("png", "svg")
_NO_IMAGE = "PNG e SVG são desenhados pela tela; aqui, use mmd (Mermaid) ou md (Markdown)"


def _format(value: str) -> str:
    if value.lower() in _IMAGES:
        raise argparse.ArgumentTypeError(_NO_IMAGE)
    if value not in _WRITERS:
        raise argparse.ArgumentTypeError(f"formato desconhecido: {value}; use mmd ou md")
    return value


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
        epilog='"pasta" roda só neste computador; "descricao" envia o texto à DeepSeek.',
    )
    modes = parser.add_subparsers(dest="modo", required=True, metavar="{pasta,descricao}")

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
    _add_result(text)
    return parser


def _from_folder(args: argparse.Namespace) -> logic.Graph:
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
    if result.truncated:
        print(
            "Aviso: limite de itens atingido; o diagrama está incompleto. Aumente --limite.",
            file=sys.stderr,
        )
    return result.graph


def _from_text(args: argparse.Namespace, client: AIClient | None) -> logic.Graph:
    messages = logic.build_messages(cli.read_text(args.arquivo))
    answer = asyncio.run(logic.describe(client_or_env(client), args.modelo, messages, args.direcao))
    if args.uso:
        show_usage(answer.usage)
    return answer.graph


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.saida is not None and args.saida.suffix.lower().lstrip(".") in _IMAGES:
        parser.error(f"--saida {args.saida.name}: {_NO_IMAGE}")

    def action() -> None:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        graph = _from_folder(args) if args.modo == "pasta" else _from_text(args, client)
        cli.write_output(args, _WRITERS[args.formato](graph))

    return cli.run(action, logic.DiagramError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
