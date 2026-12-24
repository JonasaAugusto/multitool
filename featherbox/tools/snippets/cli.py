"""Snippets pela linha de comando: ``python -m snippets.cli buscar deploy --dados meus.json``."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import sys
import tempfile
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError, AIResponseError
from featherbox_kit.cli_ai import (
    SendingRefused,
    add_ai,
    add_confirmation,
    add_preview,
    client_or_env,
    confirm_sending,
    deepseek_client,
    show_sending,
    show_usage,
)
from featherbox_kit.data import JsonData

from . import generate, logic, runner

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

CONFIRM = "rodar"
CONFIRM_RISK = "assumo o risco"  # sem revisão, com risco alto ou não avaliado
_SENT = "o tipo de terminal e o comando, com o que foi reconhecido mascarado"
_REFUSED = 2
_INTERRUPTED = 130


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


def _review_text(outcome: logic.ReviewOutcome, assessment: logic.Assessment) -> str:
    lines = [_one_line(logic.risk_headline(outcome, assessment)), "Verificação local:"]
    lines += [f"• {line}" for line in logic.local_check_lines(assessment)]
    review = outcome.review
    if review is not None:
        lines += [f"Avaliação da IA: {logic.RISK_LABELS[review.risk].lower()}"]
        lines.append(_one_line(review.summary))
        lines += [f"• {_one_line(reason)}" for reason in review.reasons]
    return "\n".join(lines) + "\n"


def _warn_withheld(request: logic.ReviewRequest) -> None:
    """Antes do envio: onde há segredo ou dado pessoal, sem mostrar o valor."""
    for item in request.withheld:
        print(f"Segredo ocultado, não será enviado à IA: {item}", file=sys.stderr)
    for item in request.personal:
        print(f"Dado pessoal ocultado, não será enviado à IA: {item}", file=sys.stderr)
    if request.warnings:
        print(
            f"Aviso: {logic.meaning_warning(request)} Use --sem-mascara para enviar como está.",
            file=sys.stderr,
        )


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
    if not args.ver_envio:
        cli.check_output(args)
    _, shell, text = _command(args)
    command = logic.prepare_command(text)
    request = logic.review_request(shell, command, personal=not args.sem_mascara)
    _warn_withheld(request)
    if left := generate.remaining(command):
        print(f"Preencha antes de rodar: {', '.join(left)}", file=sys.stderr)
    if args.ver_envio:
        show_sending(request.sending())
        return 0
    client = client_or_env(client)
    confirm_sending(request.sending(), yes=args.sim)
    outcome = asyncio.run(logic.send_review(client, args.modelo, request))
    if outcome.review is None:
        raise AIError(outcome.failure)
    assessment = logic.assess(shell, command, outcome)
    cli.write_output(args, _review_text(outcome, assessment))
    if args.uso:
        show_usage(outcome.usage, args.modelo)
    return 0


def _generate(args: argparse.Namespace, client: AIClient | None) -> int:
    """Só escreve o comando. Não há, de propósito, opção que também o execute."""
    if not args.ver_envio:
        cli.check_output(args)
    request = generate.prepare(args.descricao, args.tipo, personal=not args.sem_mascara)
    if args.ver_envio:
        show_sending(request.sending())
        return 0
    client = client_or_env(client)
    confirm_sending(request.sending(), yes=args.sim)
    try:
        result = asyncio.run(generate.generate(client, args.modelo, request))
    except AIResponseError as error:
        if args.uso:  # recusada, mas cobrada
            show_usage(error.usage, args.modelo)
        raise
    # Os avisos saem antes do comando.
    lines = [result.headline, *generate.report_lines(result), generate.NO_GUARANTEE]
    print(_visible("\n".join((*lines, "Nada foi executado."))), file=sys.stderr, flush=True)
    cli.write_output(args, result.command + "\n")
    if args.uso:
        show_usage(result.usage, args.modelo)
    return 0


# -- execução ---------------------------------------------------------------------
def _is_terminal(stream: Any) -> bool:
    """Uma pessoa está ali. No Windows, isatty() também diz sim para o NUL."""
    try:
        if not stream.isatty():
            return False
        if sys.platform != "win32":
            return True
        import msvcrt

        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong())))
    except (AttributeError, OSError, ValueError):
        return False


def _ask(question: str) -> str:
    """Uma linha digitada depois da pergunta; o que foi digitado ou colado antes é descartado."""
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getwch()
    print(question, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline()


@contextmanager
def _temp_dir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="snippets-", ignore_cleanup_errors=True) as folder:
        yield Path(folder)


def _approved(title: str, plan: runner.ExecutionPlan, outcome: logic.ReviewOutcome) -> bool:
    """Mostra tudo o que vai rodar e só devolve True com a confirmação digitada."""
    lines = plan.command.split("\n")
    shown = "\n".join(f"  | {line}" for line in lines)
    assessment = logic.assess(plan.shell, plan.command, outcome)
    word = CONFIRM_RISK if assessment.needs_confirmation else CONFIRM
    print(
        f"{_review_text(outcome, assessment)}\n"
        + (f"Snippet: {_one_line(logic.hide_secrets(title))}\n" if title else "")
        + f"Comando exato ({logic.KIND_LABELS[plan.shell]}, {len(lines)} linha(s)):\n{shown}\n"
        f"Chamada: {plan.invocation}\n"
        f"Pasta de trabalho: {_one_line(str(plan.cwd))}\n",
        file=sys.stderr,
    )
    answer = _ask(f'Para executar, digite "{word}" e Enter. Qualquer outra resposta nega: ')
    return answer.strip().casefold() == word


def _execute(plan: runner.ExecutionPlan) -> int:
    """Roda o comando já aprovado e devolve o código de saída dele."""
    run = runner.CommandRun(plan, _temp_dir)
    run.start()
    try:
        finished = False
        while not finished:
            finished = run.wait(0.1)  # antes do drain, para não perder o final da saída
            sys.stdout.write(run.drain())
            sys.stdout.flush()
    except KeyboardInterrupt:
        print("Interrompido.", file=sys.stderr)
        return _INTERRUPTED
    finally:
        if not run.done:
            run.stop()
            run.wait(5)
    code = run.exit_code or 0
    return code - 2**32 if code >= 2**31 else code  # o Windows usa 32 bits sem sinal


def _run(args: argparse.Namespace, client: AIClient | None) -> int:
    if args.ver_envio:  # só mostra: não envia, não pergunta e não executa
        return _review(args, client)
    # A saída de erros também: é nela que o comando e a pergunta aparecem.
    if not (_is_terminal(sys.stdin) and _is_terminal(sys.stderr)):
        print(
            "Erro: rodar exige uma pessoa em um terminal para ler o comando e confirmar.",
            file=sys.stderr,
        )
        return _REFUSED
    if sys.platform != "win32":
        raise logic.SnippetError("A execução só funciona no Windows.")
    title, shell, text = _command(args)
    if left := generate.remaining(text):
        raise logic.SnippetError(f"Preencha antes de rodar: {', '.join(left)}. Nada foi executado.")
    folder = args.pasta.resolve() if args.pasta else None
    if folder and not folder.is_dir():
        raise logic.SnippetError(f"A pasta de trabalho não existe: {folder}")
    plan = runner.build_plan(shell, text, folder)
    outcome = logic.ReviewOutcome(failure="Você pediu para não enviar o comando à IA.")
    if not args.sem_revisao:
        request = logic.review_request(plan.shell, plan.command, personal=not args.sem_mascara)
        try:
            client = client_or_env(client)
            _warn_withheld(request)
            confirm_sending(request.sending())  # sem --sim: aqui há sempre uma pessoa
            print("Enviando o comando para revisão…", file=sys.stderr)
            outcome = asyncio.run(logic.send_review(client, args.modelo, request))
        except SendingRefused as error:
            raise logic.SnippetError(
                "envio não confirmado; nada foi enviado nem executado. Para rodar sem a IA, use "
                "--sem-revisao."
            ) from error
        except AIError as error:
            outcome = logic.ReviewOutcome(failure=f"Falta a chave: {error}")
        if args.uso:
            show_usage(outcome.usage, args.modelo)
    if not _approved(title, plan, outcome):
        print("Execução negada. Nada foi executado.", file=sys.stderr)
        return 1
    return _execute(plan)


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


def _add_preview(parser: Any) -> None:
    # Em "rodar", só esta opção exclui --sem-revisao; por isso não é a do kit, que traz as duas.
    parser.add_argument(
        "--ver-envio",
        action="store_true",
        help="mostra o texto exato que iria à IA, já mascarado, e sai sem enviar nem executar",
    )


def _add_mask(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sem-mascara",
        action="store_true",
        help="envia CPF, CNPJ, e-mail e telefone como estão; senhas, chaves e tokens reconhecidos "
        "continuam mascarados",
    )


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
    _add_preview(review)
    _add_mask(review)
    add_confirmation(review)
    add_ai(review, _SENT)
    cli.add_output(review)
    review.set_defaults(run=_review, source=review)

    create = commands.add_parser(
        "gerar",
        help="escreve um comando a partir de uma descrição, sem executar",
        epilog=(
            "O comando sai na saída padrão e os avisos, na de erros. Nada é executado: leia antes "
            "de usar."
        ),
    )
    create.add_argument("descricao", help="o que o comando deve fazer, entre aspas")
    create.add_argument("--tipo", choices=logic.SHELLS, required=True)
    add_preview(create)
    add_confirmation(create)
    add_ai(create, "o tipo de terminal e a descrição, com o que foi reconhecido mascarado,")
    cli.add_output(create)
    create.set_defaults(run=_generate)

    run = commands.add_parser(
        "rodar",
        help="revisa, mostra o comando e só executa depois da confirmação digitada",
        epilog=(
            f'A confirmação é "{CONFIRM}" ou, sem revisão, com risco alto ou sem avaliação '
            f'local completa, "{CONFIRM_RISK}"; '
            "não há opção que a dispense e a entrada redirecionada é recusada (código 2). "
            "O código de saída é o do próprio comando; 1 também indica que ele não foi executado "
            f"e {_INTERRUPTED}, que foi interrompido com Ctrl+C."
        ),
    )
    _add_source(run)
    run.add_argument("--pasta", type=Path, help="pasta de trabalho (padrão: a do usuário)")
    sending = run.add_mutually_exclusive_group()
    _add_preview(sending)
    _add_mask(run)
    sending.add_argument(
        "--sem-revisao",
        action="store_true",
        help="não envia o comando à IA; a confirmação passa a ser a de risco",
    )
    add_ai(run, f"{_SENT}, salvo com --sem-revisao,")
    run.set_defaults(run=_run, source=run)
    return parser


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    if "source" in args:
        _check_source(args.source, args)
    return cli.run(lambda: args.run(args, client), logic.SnippetError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
