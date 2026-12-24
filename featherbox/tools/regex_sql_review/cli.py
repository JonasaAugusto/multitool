"""Revisão e teste pela linha de comando: ``python -m regex_sql_review.cli consulta.sql``.

``python -m regex_sql_review.cli testar --regex '^a+$' --exemplo texto.txt`` testa sem usar IA.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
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

from . import logic, suggestion, tester

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _report(review: logic.Review, verdict: suggestion.Verdict) -> str:
    text = logic.render(review)
    if review.suggestion:
        lines = "".join(f"\n- {line}" for line in verdict.lines)
        refused = "" if verdict.usable else " (RECUSADA NA CONFERÊNCIA)"
        text += f"\n\nCONFERÊNCIA DA SUGESTÃO\n{verdict.title}{lines}"
        text += f"\n\nVERSÃO SUGERIDA{refused}\n{review.suggestion}"
    return f"{text}\n"


def _add_examples(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("teste da regex, só neste computador (nada disto é enviado)")
    group.add_argument("--exemplo", help='texto de teste em UTF-8; "-" lê da entrada padrão')
    group.add_argument("--devem", type=Path, help="arquivo com um exemplo que deve casar por linha")
    group.add_argument(
        "--nao-devem", type=Path, help="arquivo com um exemplo que não deve casar por linha"
    )


def _add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--opcoes",
        default="",
        help="opções da regex, juntas: i (ignora maiúsculas), m, s e x; ex.: im",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explica uma regex ou consulta SQL e aponta problemas. O SQL nunca é "
        "executado; a regex sugerida é testada neste computador.",
        epilog='Para testar uma regex sem IA, use "testar" como primeiro argumento '
        '("testar --help" mostra como). Um arquivo com esse nome é indicado como ./testar.',
    )
    parser.add_argument("arquivo", help='trecho em UTF-8; "-" lê da entrada padrão')
    parser.add_argument(
        "--tipo",
        choices=list(logic.KINDS),
        default="auto",
        help="tipo do trecho (padrão: auto, que detecta)",
    )
    parser.add_argument("--dialeto", default="", help="banco ou motor: PostgreSQL, Python (re)...")
    parser.add_argument("--contexto", default="", help="tabelas, índices, volume ou exemplos")
    _add_flags(parser)
    _add_examples(parser)
    add_preview(parser)
    add_confirmation(parser)
    add_ai(parser, "o trecho, o dialeto, as opções e o contexto")
    cli.add_output(parser)
    return parser


def _test_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="regex_sql_review testar",
        description="Testa uma regex com o motor do Python, neste computador e sem IA. Uma regex "
        f"que passa de {tester.SECONDS:g} segundos num texto é encerrada.",
        epilog="Sai com 0 se terminou, mesmo sem casamento, e com 1 se a regex é inválida, "
        "estourou o tempo ou falhou em algum exemplo.",
    )
    parser.add_argument(
        "--regex", required=True, help="a expressão; se começa com hífen, use --regex='-a'"
    )
    _add_flags(parser)
    _add_examples(parser)
    cli.add_output(parser)
    return parser


def _examples(args: argparse.Namespace) -> tuple[tester.Examples, str]:
    accept, reject = (
        cli.read_text(path) if path is not None else "" for path in (args.devem, args.nao_devem)
    )
    sample = cli.read_text(args.exemplo) if args.exemplo is not None else ""
    return tester.read_examples(accept, reject), sample


def _line(match: tester.Match) -> str:
    """Posições, trecho e grupos, separados por tabulação."""
    groups = [*enumerate(match.groups, 1), *match.names.items()]
    parts = [match.text, *(f"{name}={value}" for name, value in groups if value is not None)]
    return "\t".join([f"{match.start}-{match.end}", *map(tester.visible, parts)]) + "\n"


def _test(argv: list[str]) -> int:
    parser = _test_parser()
    args = parser.parse_args(argv)
    if args.exemplo is None and args.devem is None and args.nao_devem is None:
        parser.error("informe --exemplo, --devem ou --nao-devem.")

    def action() -> int:
        cli.check_output(args)
        examples, sample = _examples(args)
        checked = tester.check(args.regex, examples, sample, args.opcoes)
        cli.write_output(args, "".join(map(_line, checked.sample.matches)))
        if checked.sample.more:
            print(f"Só os primeiros {tester.MAX_MATCHES} casamentos.", file=sys.stderr)
        if args.exemplo is not None and not checked.sample.matches:
            print("Nenhum casamento.", file=sys.stderr)
        for failure in checked.failures:
            print(failure, file=sys.stderr)
        if examples:
            total = len(examples.texts)
            passed = total - len(checked.failures)
            print(f"Exemplos: passou em {passed} de {total}.", file=sys.stderr)
        return 1 if checked.failures else 0

    return cli.run(action, tester.RegexError)


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["testar"]:
        return _test(argv[1:])
    parser = _parser()
    args = parser.parse_args(argv)
    if args.arquivo == "-" and args.exemplo == "-":
        parser.error("a entrada padrão só pode ser usada uma vez.")

    def action() -> None:
        # Tudo antes do envio, para não gastar tokens com um pedido que não daria certo.
        if not args.ver_envio:
            cli.check_output(args)
        # A quebra de linha final é do arquivo, não da expressão regular.
        code = cli.read_text(args.arquivo).rstrip("\n")
        request = logic.build_request(
            code,
            args.tipo,
            args.dialeto,
            args.contexto,
            flags=args.opcoes,
            personal=not args.sem_mascara,
        )
        if request.warnings:
            print(
                f"Aviso: {logic.meaning_warning(request)} Use --sem-mascara para enviar como está.",
                file=sys.stderr,
            )
        if args.ver_envio:
            show_sending(request.sending())
            return
        examples, sample = _examples(args)
        ready = client_or_env(client)
        confirm_sending(request.sending(), yes=args.sim)
        result = asyncio.run(logic.review(ready, args.modelo, request))
        verdict = suggestion.verify(
            result, request.code, examples, sample, request.flags, args.dialeto
        )
        cli.write_output(args, _report(result, verdict))
        if not verdict.usable:
            print(verdict.title, file=sys.stderr)
        if args.uso:
            show_usage(result.usage, result.model or args.modelo)

    return cli.run(action, logic.ReviewError, tester.RegexError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
