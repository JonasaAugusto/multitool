"""Snippets pela linha de comando: ``python -m snippets.cli buscar deploy --dados meus.json``."""

from __future__ import annotations

import argparse
import asyncio
import sys
import unicodedata
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage
from featherbox_kit.data import JsonData

from . import logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _visible(text: str) -> str:
    """Troca por "?" o que mudaria o terminal ou enganaria a leitura (cores, inversão de texto).

    Título e descrição de um arquivo e a resposta da IA não são confiáveis.
    """
    return "".join(
        "?" if unicodedata.category(c)[0] == "C" and c not in "\n\t" else c for c in text
    )


def _one_line(text: str) -> str:
    return " ".join(_visible(text).split())


def _stored(path: Path) -> list[tuple[str, logic.Snippet]]:
    if not path.is_file():  # JsonData trataria como uma biblioteca vazia
        raise logic.SnippetError(f"O arquivo de dados não existe: {path}")
    return logic.stored_snippets(JsonData(path))


def _command(args: argparse.Namespace) -> tuple[str, str, str]:
    """(título, terminal, texto) do snippet salvo ou do arquivo indicado."""
    if args.arquivo is not None:
        return "", args.tipo, cli.read_text(args.arquivo)
    snippet = logic.find_one(_stored(args.dados), args.snippet)
    if snippet.kind not in logic.SHELLS:
        raise logic.SnippetError("Este snippet é só texto; não é um comando.")
    return snippet.title, snippet.kind, snippet.content


def _review_text(outcome: logic.ReviewOutcome) -> str:
    review = outcome.review
    if review is None:
        return f"NÃO HOUVE REVISÃO deste comando. {_one_line(outcome.failure)}\n"
    lines = [f"{logic.RISK_LABELS[review.risk]} (avaliação da IA, que pode errar)"]
    lines.append(_one_line(review.summary))
    lines += [f"• {_one_line(reason)}" for reason in review.reasons]
    return "\n".join(lines) + "\n"


def _search(args: argparse.Namespace, _client: AIClient | None) -> int:
    cli.check_output(args)
    found = logic.search(_stored(args.dados), " ".join(args.termos))
    lines = []
    for item_id, snippet in found:
        tags = f"  [{_one_line(', '.join(snippet.tags))}]" if snippet.tags else ""
        lines.append(f"{_one_line(item_id)}  {snippet.kind}  {_one_line(snippet.title)}{tags}\n")
    cli.write_output(args, "".join(lines))
    if not found:
        print("Nada encontrado.", file=sys.stderr)
    return 0


def _show(args: argparse.Namespace, _client: AIClient | None) -> int:
    cli.check_output(args)
    snippet = logic.find_one(_stored(args.dados), args.snippet)
    print(f"{_one_line(snippet.title)}  ·  {logic.KIND_LABELS[snippet.kind]}", file=sys.stderr)
    if snippet.description:
        print(_one_line(snippet.description), file=sys.stderr)
    # Num terminal, protege a tela; redirecionado ou em arquivo, sai exatamente como foi salvo.
    exact = args.saida is not None or not sys.stdout.isatty()
    cli.write_output(args, (snippet.content if exact else _visible(snippet.content)) + "\n")
    return 0


def _review(args: argparse.Namespace, client: AIClient | None) -> int:
    # Tudo antes do envio, para não gastar tokens com um pedido que não daria certo.
    cli.check_output(args)
    _, shell, text = _command(args)
    command = logic.prepare_command(text)
    client = client_or_env(client)
    outcome = asyncio.run(logic.review_command(client, args.modelo, shell, command))
    if outcome.review is None:
        raise AIError(outcome.failure)
    cli.write_output(args, _review_text(outcome))
    if args.uso:
        show_usage(outcome.usage)
    return 0


def _add_data(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument(
        "--dados",
        type=Path,
        required=required,
        metavar="ARQUIVO.json",
        help="biblioteca criada pela tela com a mesma opção; o arquivo NÃO é cifrado",
    )


def _add_source(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("snippet", nargs="?", help="id ou título de um snippet de --dados")
    _add_data(parser, required=False)
    parser.add_argument(
        "--arquivo", help='em vez de um snippet, um arquivo UTF-8; "-" lê da entrada'
    )
    parser.add_argument("--tipo", choices=logic.SHELLS, help="obrigatório com --arquivo")


def _check_source(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    saved = args.snippet is not None and args.dados is not None
    partial = args.snippet is not None or args.dados is not None
    from_file = args.arquivo is not None and args.tipo is not None
    if saved == from_file or (partial and from_file) or (saved and (args.arquivo or args.tipo)):
        parser.error("informe um snippet com --dados, ou --arquivo com --tipo")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Biblioteca de comandos com revisão por IA.")
    commands = parser.add_subparsers(dest="acao", required=True, metavar="ação")

    search = commands.add_parser("buscar", help="lista id, tipo, título e etiquetas")
    search.add_argument("termos", nargs="*", help="todos precisam aparecer; sem termos, lista tudo")
    _add_data(search, required=True)
    cli.add_output(search)
    search.set_defaults(run=_search)

    show = commands.add_parser("mostrar", help="mostra o conteúdo de um snippet")
    show.add_argument("snippet", help="id ou título")
    _add_data(show, required=True)
    cli.add_output(show)
    show.set_defaults(run=_show)

    review = commands.add_parser("revisar", help="envia o comando à IA e mostra o risco")
    _add_source(review)
    add_ai(review, "o tipo de terminal e o comando inteiro")
    cli.add_output(review)
    review.set_defaults(run=_review, source=review)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    if "source" in args:
        _check_source(args.source, args)
    return cli.run(lambda: args.run(args, client), logic.SnippetError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
