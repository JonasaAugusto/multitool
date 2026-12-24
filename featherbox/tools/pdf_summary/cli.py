"""Resumo pela linha de comando: ``python -m pdf_summary.cli edital.pdf --foco prazos``."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

import httpx

from featherbox_kit import cli, net
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_preview,
    client_or_env,
    deepseek_client,
    show_sending,
    show_usage,
)
from featherbox_kit.deepseek import DeepSeekModel
from featherbox_kit.outgoing import Sending

from . import digest, fetch, logic, source
from .report import to_markdown
from .spending import Limited, highest_cost

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_TRICKY = re.compile(_CONTROL.pattern[:-1] + r"\u200b-\u200f\u202a-\u202e\u2060-\u2069]")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Resume um PDF, uma página pública ou um texto.",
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
        "--so-texto", action="store_true", help="mostra o texto extraído, sem enviar nada à IA"
    )
    parser.add_argument(
        "--sim",
        action="store_true",
        help="envia sem mostrar a prévia nem perguntar; para uso em scripts",
    )
    add_ai(parser, "o texto extraído e o foco")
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
    cost = highest_cost(sending, args.modelo or str(DeepSeekModel.FLASH))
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


def _summarize(
    args: argparse.Namespace, client: AIClient | None, found: source.Source
) -> tuple[str, bool]:
    """O Markdown e se faltou alguma parte."""
    request = digest.prepare_digest(found.document, args.foco, personal=not args.sem_mascara)
    if args.ver_envio:
        show_sending(request.preview())
        _say(highest_cost(request.preview(), args.modelo or str(DeepSeekModel.FLASH)))
        return "", False
    _confirm(args, request.preview())
    try:
        result = asyncio.run(
            digest.digest(
                Limited(client),
                args.modelo,
                request,
                on_progress=lambda done, total: _say(f"{done} de {total} partes prontas."),
            )
        )
    except KeyboardInterrupt:
        _say("Cancelado. O que já foi enviado pode ser cobrado.")
        result = digest.assemble(request)
    if args.uso:
        show_usage(result.usage, result.model)
    if not result.parts:
        raise AIError(next(iter(request.errors.values()), "nenhuma parte chegou."))
    _warn(result.warnings)
    return to_markdown(result, found.document.source), bool(result.missing)


def main(
    argv: list[str] | None = None,
    client: AIClient | None = None,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """``resolver`` e ``transport`` trocam o DNS e a rede nos testes."""
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> int:
        local = args.so_texto or args.ver_envio
        # Antes de baixar e de enviar: destino, foco e chave.
        if not args.ver_envio:
            cli.check_output(args)
        if len(args.foco.strip()) > logic.MAX_FOCUS_CHARS:
            raise logic.SummaryError(
                f"Foco longo demais (máximo de {logic.MAX_FOCUS_CHARS} caracteres)."
            )
        ai = None if local else client_or_env(client)
        found = _load(args, resolver, transport)
        incomplete = False
        if args.so_texto:
            _warn(found.document.warnings)
            text = f"{found.document.text}\n"
        else:
            text, incomplete = _summarize(args, ai, found)
        if args.ver_envio:
            return 0
        # O documento é de terceiros: sem códigos que mexam no terminal.
        cli.write_output(args, _CONTROL.sub("", text))
        return 1 if incomplete else 0

    return cli.run(action, logic.SummaryError, net.NetError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
