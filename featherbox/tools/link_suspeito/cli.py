"""Análise de link ou e-mail suspeito pela linha de comando: ``python -m link_suspeito.cli``."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import add_ai, client_or_env, deepseek_client, show_usage

from . import ai_review, logic
from .findings import unlink

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

_LEVELS = {1: "leve", 2: "médio", 3: "grave"}
_EPILOG = """\
Nada é aberto e, sem --ia, nada sai do computador. O código de saída é 0 sempre que a
análise termina, seja qual for o grau: leia o resultado. 1 é falha e 2 é uso errado.

Ponha o link entre aspas simples (ou duplas, no Windows): sem elas, o terminal interpreta o "&".
Com "-" no lugar do link, ele é lido da entrada padrão.

Com --ia, o texto que seria enviado aparece antes, sem parâmetros de link, e-mails nem números
longos, e só sai se você digitar "enviar". Se a IA falhar, a análise local sai do mesmo jeito, com
código 1."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Procura indícios de golpe em um link ou e-mail, sem abrir nada. Não encontrar "
        "indício não quer dizer que não seja golpe.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("link", nargs="?", metavar="LINK", help="endereço a analisar, ou -")
    source.add_argument("--eml", metavar="ARQUIVO", help="e-mail salvo em .eml, ou -")
    parser.add_argument("--json", action="store_true", help="resultado em JSON")
    parser.add_argument("--ia", action="store_true", help="pede também a opinião da IA")
    parser.add_argument(
        "--confirmo-envio", action="store_true", help="com --ia, envia sem perguntar (para scripts)"
    )
    add_ai(parser, "com --ia, os textos mostrados na tela")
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


def _second_opinion(
    result: logic.Analysis, args: argparse.Namespace, client: AIClient | None
) -> ai_review.Opinion | None:
    """Mostra o texto exato e só envia com a confirmação. None se a pessoa não quis."""
    text = ai_review.prepare(result)
    ai_review.check_outgoing(text)
    client = client_or_env(client)  # sem chave, nem pergunta
    print(f"Texto para a DeepSeek:\n\n{text}\n", file=sys.stderr)
    if not args.confirmo_envio:
        print(
            "Confira se sobrou algo pessoal: a limpeza automática não reconhece tudo.\n"
            'Digite "enviar" para enviar este texto: ',
            end="",
            file=sys.stderr,
            flush=True,
        )
        if sys.stdin.readline().strip().lower() != "enviar":
            print("Nada foi enviado.", file=sys.stderr)
            return None
    opinion = asyncio.run(ai_review.review(client, args.modelo, text))
    if args.uso:
        show_usage(opinion.usage)
    return opinion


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


def _to_json(result: logic.Analysis, opinion: ai_review.Opinion | None) -> str:
    data = dataclasses.asdict(result)
    del data["text"]  # é a própria mensagem, e não um resultado
    data |= {"advice": logic.advice(result.verdict), "limits": logic.LIMITS}
    if opinion:
        data["ai"] = {
            "verdict": logic.VERDICTS[opinion.level],
            "reasons": opinion.reasons,
            "questions": opinion.questions,
            "combined_verdict": ai_review.combined(result.verdict, opinion),
            "caution": ai_review.CAUTION,
        }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.confirmo_envio and not args.ia:
        parser.error("--confirmo-envio só vale com --ia")
    if args.ia and not args.confirmo_envio and not sys.stdin.isatty():
        parser.error("sem um terminal para perguntar, --ia exige --confirmo-envio")

    def action() -> int:
        cli.check_output(args)
        if args.eml is not None:
            result = logic.analyze_email(_read(args.eml, logic.MAX_BYTES))
        elif args.link == "-":
            result = logic.analyze_link(_read("-", 100_000).decode("utf-8-sig", "replace"))
        else:
            result = logic.analyze_link(args.link)
        opinion, code = None, 0
        try:
            if args.ia:
                opinion = _second_opinion(result, args, client)
        except (logic.InputError, AIError) as error:
            print(f"Sem a opinião da IA: {error}", file=sys.stderr)
            code = 1
        finally:  # o resultado local sai mesmo com Ctrl+C durante o pedido
            text = _to_json(result, opinion) if args.json else render(result)
            if opinion and not args.json:
                text += f"\nSegunda opinião da IA\n{ai_review.render(result.verdict, opinion)}\n"
            cli.write_output(args, text)
        return code

    return cli.run(action, logic.InputError)


if __name__ == "__main__":
    raise SystemExit(main())
