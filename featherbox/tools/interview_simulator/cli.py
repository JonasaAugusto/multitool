"""Entrevista pela linha de comando: ``python -m interview_simulator.cli "Banca de TCC"``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError, AIResponseError, Usage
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
from featherbox_kit.data import JsonData
from featherbox_kit.outgoing import sending

from . import history, logic

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente

END = "/fim"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simula uma entrevista: uma pergunta por vez, feedback e avaliação final.",
        epilog=f"As respostas são lidas da entrada padrão, uma por linha. {END} ou o fim da "
        "entrada encerra e pede a avaliação. Antes de cada envio, o texto exato aparece, e o "
        "comando pergunta se pode enviar.",
    )
    parser.add_argument("tema", nargs="?", help="tema da entrevista: vaga, banca, assunto")
    parser.add_argument(
        "--contexto",
        metavar="ARQUIVO",
        help="texto em UTF-8 com detalhes: nível, descrição da vaga, resumo do projeto",
    )
    add_ai(parser, "o tema, o contexto e as respostas")
    add_preview(parser)
    add_confirmation(parser)
    group = parser.add_argument_group("entrevistas guardadas", "Sem --guardar, nada é guardado.")
    group.add_argument(
        "--dados",
        type=Path,
        metavar="ARQUIVO",
        help="arquivo JSON das entrevistas guardadas; NÃO é cifrado: quem o abrir lê tudo",
    )
    group.add_argument(
        "--guardar",
        action="store_true",
        help="guarda esta entrevista em --dados ao terminar; o contexto não é guardado",
    )
    action = group.add_mutually_exclusive_group()
    action.add_argument(
        "--historico", action="store_true", help="mostra as entrevistas de --dados e sai"
    )
    action.add_argument(
        "--apagar-historico",
        action="store_true",
        help="apaga todas as entrevistas de --dados, sem perguntar, e sai",
    )
    cli.add_output(parser)
    return parser


def _check_usage(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    stored = args.historico or args.apagar_historico
    if args.contexto == "-":
        parser.error("--contexto precisa ser um arquivo: a entrada padrão é das respostas")
    if stored and (args.tema is not None or args.guardar or args.ver_envio or args.sim):
        parser.error("--historico e --apagar-historico não fazem entrevista: use só com --dados")
    if not stored and args.tema is None:
        parser.error("diga o tema da entrevista")
    if (stored or args.guardar) and args.dados is None:
        parser.error("--guardar, --historico e --apagar-historico precisam de --dados")
    if args.dados and args.saida and args.dados.resolve() == args.saida.resolve():
        parser.error("--dados e --saida precisam ser arquivos diferentes")


def _show_history(args: argparse.Namespace, data: JsonData) -> None:
    cli.check_output(args)
    found = [logic.render_saved(interview) for _, interview in history.saved(data)]
    if lost := history.unreadable(data):
        _note(f"Aviso: {lost} registro(s) não puderam ser lidos e continuam no arquivo.")
    if found:
        cli.write_output(args, f"\n\n{'=' * 60}\n\n".join(found) + "\n")
    else:
        _note("Nenhuma entrevista guardada.")


def _save(session: _Session, data: JsonData) -> None:
    history.save(data, logic.to_record(session.interview, session.summary))
    _note(f"Entrevista guardada em {data.path}. O arquivo não é cifrado: quem o abrir lê tudo.")


def _note(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _read_line() -> str | None:
    """Próxima linha, sem espaços nas pontas; None no fim da entrada."""
    line = sys.stdin.buffer.readline()
    return line.decode("utf-8-sig").strip() if line else None


class _Session:
    def __init__(self, interview: logic.Interview, client: AIClient, args) -> None:
        self.interview, self.client, self.model = interview, client, args.modelo
        self.yes = args.sim
        self.pending = ""  # resposta que a IA ainda não recebeu
        self.blocks: list[str] = []
        self.usage = Usage()
        self.summary: logic.Summary | None = None
        # Com --saida o resultado é o arquivo; a conversa vira andamento.
        self.stream = sys.stdout if args.saida is None else sys.stderr

    def say(self, who: str, text: str) -> None:
        self.blocks.append(f"{who}:\n{text}\n")
        print(self.blocks[-1], file=self.stream, flush=True)

    def _confirm(self, request: logic.Request) -> None:
        """Mostra o que vai sair. Depois do começo, só o que ainda não apareceu no terminal."""
        shown = sending([request.messages], request.protected)
        if self.interview.started:
            shown = replace(
                shown,
                text=request.messages[-1]["content"],
                instructions="As mesmas do começo, com o tema, o contexto e a conversa até aqui.",
            )
        confirm_sending(shown, yes=self.yes)

    def _ask(self, runner: asyncio.Runner, call: Coroutine[Any, Any, Any]) -> Any:
        try:
            result = runner.run(call)
        except AIResponseError as error:
            self.usage += error.usage  # a resposta recusada também é cobrada
            raise
        self.usage += result.usage
        for warning in result.warnings:
            _note(f"Aviso: {warning}")
        return result

    def run(self) -> None:
        self._confirm(self.interview.start_request())
        with asyncio.Runner() as runner:  # um laço só: o cliente pode manter conexões abertas
            first = self._ask(runner, self.interview.start(self.client, self.model))
            _note(f"Responda em uma linha e tecle Enter. {END} encerra e avalia.\n")
            self.say("Entrevistador", first.question)
            while not self.interview.finished:
                line = _read_line()
                if line is None:
                    self._finish(runner)
                elif line == END:
                    try:
                        self._finish(runner)
                    except AIError as error:
                        _note(f"Erro: {error} Digite {END} para tentar de novo.")
                elif line or self.pending:
                    self._answer(runner, line or self.pending)

    def _answer(self, runner: asyncio.Runner, text: str) -> None:
        if self.interview.answers >= logic.MAX_ANSWERS:
            _note(f"Limite de {logic.MAX_ANSWERS} respostas atingido. Digite {END}.")
            return
        try:
            text = self.interview.check_answer(text)
        except logic.InputError as error:
            _note(f"Erro: {error}")
            return
        self.pending = text
        try:
            self._confirm(self.interview.answer_request(text))
            turn = self._ask(runner, self.interview.answer(self.client, self.model, text))
        except AIError as error:
            _note(
                f"Erro: {error} A resposta foi mantida: tecle Enter para enviá-la de novo ou "
                "escreva outra no lugar."
            )
            return
        self.pending = ""
        self.blocks.append(f"Você:\n{text}\n")  # no terminal, já apareceu ao ser digitada
        self.say("Feedback", turn.feedback)
        self.say("Notas", logic.render_scores(turn.scores))
        self.say("Entrevistador", turn.question)

    def _finish(self, runner: asyncio.Runner) -> None:
        if not self.interview.answers:
            raise logic.InputError("nenhuma resposta chegou à IA; não há o que avaliar.")
        if self.pending:
            _note("Aviso: a última resposta não chegou à IA e fica fora da avaliação.")
        self._confirm(self.interview.finish_request())
        self.summary = self._ask(runner, self.interview.finish(self.client, self.model))
        self.say("Avaliação final", logic.render_summary(self.summary))

    def transcript(self) -> str:
        """A conversa como na tela, mais a resposta que não chegou a ser enviada."""
        lost = [f"Você (não enviada):\n{self.pending}\n"] if self.pending else []
        return "\n".join([*self.blocks, *lost])


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    _check_usage(parser, args)
    data = JsonData(args.dados) if args.dados else None

    def action() -> None:
        if args.historico:
            return _show_history(args, data)
        if args.apagar_historico:
            return _note(f"Entrevistas apagadas: {history.clear(data)}.")
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        cli.check_output(args)
        context = cli.read_text(args.contexto) if args.contexto else ""
        interview = logic.Interview(args.tema, context, personal=not args.sem_mascara)
        if args.ver_envio:
            request = interview.start_request()
            show_sending(sending([request.messages], request.protected))
            _note("\nCada resposta gera outro pedido, com a conversa até ali.")
            return None
        if args.guardar:
            history.saved(data)  # um arquivo ilegível é recusado antes de gastar tokens
        session = _Session(interview, client_or_env(client), args)
        try:
            session.run()
        finally:
            # Mesmo com falha ou Ctrl+C, o que já foi respondido não se perde.
            if args.uso:
                show_usage(session.usage)
            try:
                if args.saida and (session.interview.answers or session.pending):
                    cli.write_output(args, session.transcript())
            finally:
                if args.guardar and session.interview.answers:
                    _save(session, data)
        return None

    return cli.run(action, logic.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
