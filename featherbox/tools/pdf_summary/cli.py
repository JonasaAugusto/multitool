"""Resumo e perguntas pela linha de comando: ``python -m pdf_summary.cli edital.pdf``."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import httpx

from featherbox_kit import cli, net
from featherbox_kit.ai import AIClient, AIError, AIResponseError
from featherbox_kit.cli_ai import (
    add_ai,
    add_preview,
    client_or_env,
    deepseek_client,
    show_sending,
    show_usage,
)
from featherbox_kit.deepseek import DeepSeekModel
from featherbox_kit.files import FileError, check_destination, saving_to
from featherbox_kit.outgoing import Sending

from . import digest, fetch, logic, merge, pages, questions, source
from .report import answer_markdown, numbered_text, to_markdown
from .spending import Limited, highest_cost

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_TRICKY = re.compile(_CONTROL.pattern[:-1] + r"\u200b-\u200f\u202a-\u202e\u2060-\u2069]")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Resume um PDF, uma página pública ou um texto, ou responde a uma pergunta.",
        epilog="Antes de cada envio, o texto exato aparece e a pergunta é feita no terminal. Com "
        "--so-texto e com --ver-envio, nada é enviado e não é preciso chave. Com --url, este "
        "computador acessa o site; endereços locais ou privados são recusados.",
    )
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument(
        "arquivo", nargs="?", help='PDF, HTML ou texto deste computador; "-" lê da entrada padrão'
    )
    origin.add_argument("--url", help="página, PDF ou texto público; sem esquema, usa https")
    parser.add_argument("--foco", default="", help="o que priorizar: prazos, requisitos, riscos")
    parser.add_argument(
        "--so-texto",
        action="store_true",
        help="mostra o texto extraído, com o número das páginas, sem enviar nada à IA",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="reconhece, neste computador, o texto das páginas digitalizadas",
    )
    parser.add_argument("--pergunta", help="responde à pergunta, em vez de resumir; é um pedido só")
    parser.add_argument(
        "--paginas",
        metavar="3,10-14",
        help="com --pergunta, as páginas a enviar (padrão: as que têm as palavras dela); com "
        "--so-texto, as que aparecem; com --ocr, só elas são reconhecidas",
    )
    parser.add_argument(
        "--juntar",
        action="store_true",
        help="depois do resumo por partes, pede à IA um resumo único: é mais um pedido, com a "
        "própria prévia",
    )
    parser.add_argument(
        "--andamento",
        type=Path,
        metavar="ARQUIVO",
        help="guarda cada parte do resumo assim que chega e, na próxima vez, só pede o que falta; "
        "o arquivo contém trechos do documento sem máscara",
    )
    parser.add_argument(
        "--sim",
        action="store_true",
        help="envia sem mostrar a prévia nem perguntar; para uso em scripts",
    )
    add_ai(parser, "o texto extraído, o foco e a pergunta")
    add_preview(parser)
    cli.add_output(parser)
    return parser


def _say(text: str) -> None:
    print(_visible(text), file=sys.stderr, flush=True)


def _visible(text: str) -> str:
    r"""O que mexe no terminal, ou não aparece nele, vira o código, como "\u001b"."""
    return _TRICKY.sub(lambda match: f"\\u{ord(match[0]):04x}", text)


def _warn(warnings: Iterable[str]) -> None:
    for warning in warnings:
        _say(f"Aviso: {warning}")


class _Refused(logic.SummaryError):
    """A pessoa não confirmou o envio."""


def _confirm(args: argparse.Namespace, sending: Sending) -> None:
    """Mostra no stderr tudo o que vai sair e só volta se a pessoa disser sim."""
    cost = highest_cost(sending, _model(args))
    count = "1 pedido" if sending.requests == 1 else f"{sending.requests} pedidos"
    if args.sim:
        _say(f"Enviando {count}. {cost}")
        return
    if not sys.stdin.isatty():
        raise _Refused(
            "não há quem confirme o envio, e nada foi enviado. Confira com --ver-envio e use --sim."
        )
    masked = ", ".join(f"{kind} {number}" for kind, number in sending.masked.items()) or "nenhum"
    _say(
        f"Instruções que serão enviadas:\n{sending.instructions}\n\n"
        f"Texto que será enviado:\n{sending.text}\n\n"
        f"Mascarados: {masked}. Nomes de pessoas e endereços não são reconhecidos: confira.\n"
        f"{count}, com cerca de {sending.tokens} tokens de entrada. {cost}"
    )
    print("Enviar à DeepSeek? [s/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("s", "sim"):
        raise _Refused("envio não confirmado; nada foi enviado.")


def _follow[T](work: Callable[..., T], stage: str) -> T:
    """Faz o trabalho local com o andamento no stderr; Ctrl+C cancela."""
    cancel, progress = threading.Event(), [0, 1]

    def report(done: int, total: int) -> None:
        progress[:] = done, max(1, total)

    return cli.follow(
        lambda: work(cancel=cancel, on_progress=report),
        cancel,
        lambda: (stage if progress[1] > 50 else "", progress[0] / progress[1]),
    )


def _load(
    args: argparse.Namespace, resolver: net.Resolver, transport: httpx.AsyncBaseTransport | None
) -> source.Source:
    stage = "Lendo as páginas"
    if args.url is not None:
        found = asyncio.run(fetch.fetch(args.url, resolver=resolver, transport=transport))
        return _follow(lambda **options: source.read_download(found, **options), stage)
    if args.arquivo == "-":
        data = cli.read_bytes("-")
        return _follow(lambda **options: source.read(data, "entrada padrão", **options), stage)
    return _follow(lambda **options: source.read_path(Path(args.arquivo), **options), stage)


def _recognize(found: source.Source, chosen: tuple[int, ...] | None) -> source.Source:
    """OCR das páginas digitalizadas; com ``--paginas``, só das que estão nela."""
    numbers = pages.pages_to_ocr(found.document)
    if chosen is not None:
        numbers = tuple(number for number in numbers if number in chosen)
    if not numbers:
        _say("Nenhuma página digitalizada para reconhecer.")
        return found
    progress = [0]
    cancel = threading.Event()

    def report(done: int, total: int) -> None:
        progress[0] = done

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        document = cli.follow(
            lambda: pages.read_scans(
                found.pdf, found.document, numbers, Path(folder), cancel=cancel, on_progress=report
            ),
            cancel,
            lambda: (f"Reconhecendo {len(numbers)} página(s)", progress[0] / len(numbers)),
        )
    return replace(found, document=document)


def _model(args: argparse.Namespace) -> str:
    return args.modelo or str(DeepSeekModel.FLASH)


def _preview(args: argparse.Namespace, sending: Sending) -> None:
    show_sending(sending)
    _say(highest_cost(sending, _model(args)))


def _digest(args: argparse.Namespace, client: AIClient, request: digest.Request) -> digest.Digest:
    """Envia o que falta; o que já chegou fica no pedido e, se pedido, em ``--andamento``."""

    def arrived(done: int, total: int) -> None:
        _say(f"{done} de {total} partes prontas.")
        if args.andamento is not None:
            try:
                with saving_to(args.andamento, replace=True) as partial:
                    partial.write_text(digest.dump(request), "utf-8")
            except (FileError, OSError):  # a parte já foi paga: o resumo segue
                _say("Aviso: o andamento não pôde ser guardado.")

    try:
        return asyncio.run(
            digest.digest(Limited(client), args.modelo, request, on_progress=arrived)
        )
    except KeyboardInterrupt:
        _say("Cancelado. O que já foi enviado pode ser cobrado.")
        return digest.assemble(request)


def _join(
    args: argparse.Namespace, client: AIClient, result: digest.Digest
) -> tuple[merge.Merged | None, bool]:
    """O resumo único e se a junção falhou. Sem ele, o resumo por partes continua valendo."""
    if result.missing:
        _say("Aviso: as partes não foram juntadas, porque falta uma.")
        return None, True
    if len(result.parts) < 2:
        _say("O resumo já é um só: não há o que juntar.")
        return None, False
    try:
        request = merge.prepare_merge(result)
        _confirm(args, request.preview())
        merged = asyncio.run(merge.merge(Limited(client), args.modelo, request))
    except _Refused as error:
        _say(f"Aviso: as partes não foram juntadas: {error}")
        return None, False
    except (logic.SummaryError, AIError) as error:
        if args.uso and isinstance(error, AIResponseError):
            show_usage(error.usage, _model(args))
        _say(f"Aviso: as partes não foram juntadas: {error}")
        return None, True
    except KeyboardInterrupt:
        _say("Aviso: junção cancelada. O que já foi enviado pode ser cobrado.")
        return None, True
    if args.uso:
        show_usage(merged.usage, merged.model)
    return merged, False


def _summarize(
    args: argparse.Namespace, client: AIClient | None, found: source.Source
) -> tuple[str, bool]:
    """O Markdown e se faltou alguma coisa."""
    request = digest.prepare_digest(found.document, args.foco, personal=not args.sem_mascara)
    if args.andamento is not None and args.andamento.exists():
        count = digest.load(request, args.andamento.read_text("utf-8"))
        _say(f"{count} de {len(request.parts)} partes já estavam guardadas.")
    if args.ver_envio:
        _preview(args, request.preview())
        if args.juntar and len(request.parts) > 1:
            _say("Juntar é mais 1 pedido, com a própria prévia depois que as partes chegarem.")
        return "", False
    if request.pending:
        _confirm(args, request.preview())
        result = _digest(args, client, request)
    else:
        result = digest.assemble(request)
    if args.uso:
        show_usage(result.usage, result.model)
    if not result.parts:
        raise AIError(next(iter(request.errors.values()), "nenhuma parte chegou."))
    merged, failed = _join(args, client, result) if args.juntar else (None, False)
    _warn(result.warnings)
    text = to_markdown(result, found.document.source, merged)
    return text, failed or bool(result.missing)


def _ask(
    args: argparse.Namespace,
    client: AIClient | None,
    found: source.Source,
    chosen: tuple[int, ...] | None,
) -> str:
    request = questions.prepare_question(
        found.document, args.pergunta, pages=chosen, personal=not args.sem_mascara
    )
    _say(f"Vai para a IA: {request.label}.")
    if args.ver_envio:
        _preview(args, request.preview())
        return ""
    _confirm(args, request.preview())
    try:
        answer = asyncio.run(questions.answer(Limited(client), args.modelo, request))
    except AIResponseError as error:
        if args.uso:
            show_usage(error.usage, _model(args))
        raise
    if args.uso:
        show_usage(answer.usage, answer.model)
    _warn(answer.warnings)
    return answer_markdown(request.question, answer, found.document.source)


def _only_text(document: pages.Document, chosen: tuple[int, ...] | None) -> str:
    if chosen is None:
        return numbered_text(document)
    kept = tuple(page for page in document.pages if page.number in chosen)
    if not document.paged or len(kept) < len(chosen):
        raise logic.SummaryError("O documento não tem todas as páginas de --paginas.")
    return numbered_text(replace(document, pages=kept))


def _check_options(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.pergunta is not None or args.so_texto:
        mode = "--so-texto" if args.so_texto else "--pergunta"
        used = (
            ("--pergunta", args.so_texto and args.pergunta is not None),
            ("--foco", args.foco),
            ("--juntar", args.juntar),
            ("--andamento", args.andamento is not None),
            ("--ver-envio", args.so_texto and args.ver_envio),
        )
        for name, present in used:
            if present:
                parser.error(f"{name} não vale com {mode}")
    elif args.paginas is not None and not args.ocr:
        parser.error("--paginas precisa de --pergunta, --so-texto ou --ocr")


def main(
    argv: list[str] | None = None,
    client: AIClient | None = None,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """``resolver`` e ``transport`` trocam o DNS e a rede nos testes."""
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    _check_options(parser, args)

    def action() -> int:
        # Antes de baixar e de enviar: destino, foco, páginas e chave.
        if not args.ver_envio:
            cli.check_output(args)
            if args.andamento is not None:
                check_destination(args.andamento, replace=True)
        if len(args.foco.strip()) > logic.MAX_FOCUS_CHARS:
            raise logic.SummaryError(
                f"Foco longo demais (máximo de {logic.MAX_FOCUS_CHARS} caracteres)."
            )
        chosen = None if args.paginas is None else source.page_numbers(args.paginas)
        ai = None if args.so_texto or args.ver_envio else client_or_env(client)
        found = _load(args, resolver, transport)
        if args.ocr:
            found = _recognize(found, chosen)
        elif pages.pages_to_ocr(found.document):
            _say("Há páginas digitalizadas, que ficam de fora. Use --ocr para reconhecê-las.")
        incomplete = False
        if args.so_texto:
            _warn(found.document.warnings)
            text = _only_text(found.document, chosen)
        elif args.pergunta is not None:
            text = _ask(args, ai, found, chosen)
        else:
            text, incomplete = _summarize(args, ai, found)
        if args.ver_envio:
            _warn(found.document.warnings)
            return 0
        # O documento é de terceiros: sem códigos que mexam no terminal.
        cli.write_output(args, _CONTROL.sub("", text))
        return 1 if incomplete else 0

    return cli.run(action, logic.SummaryError, net.NetError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
