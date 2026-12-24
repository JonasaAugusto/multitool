"""Opções de IA da linha de comando e cliente DeepSeek configurado pelo ambiente.

Separado de ``featherbox_kit.cli`` porque traz httpx à ferramenta que o importa.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import TYPE_CHECKING

from .ai import AIClient, AIError, Usage, require_key
from .ai_cost import describe

if TYPE_CHECKING:
    from .outgoing import Sending

KEY_VARIABLE = "DEEPSEEK_API_KEY"
URL_VARIABLE = "DEEPSEEK_BASE_URL"
# Mexe no terminal ou não aparece nele: poderia esconder parte do texto de quem confere.
_HIDDEN = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]"
)


class SendingRefused(AIError):
    """Ninguém confirmou o envio; nada saiu do computador."""


def add_ai(
    parser: argparse.ArgumentParser, sent: str = "o conteúdo e as opções informados"
) -> None:
    """Acrescenta ``--modelo``, ``--uso`` e o aviso de privacidade no final da ajuda.

    ``sent`` diz o que a ferramenta envia, no plural masculino.
    """
    parser.add_argument("--modelo", help="modelo da IA (padrão: o do cliente)")
    parser.add_argument("--uso", action="store_true", help="mostra no stderr os tokens usados")
    notice = (
        f"Privacidade: {sent} são enviados à DeepSeek e saem deste computador. "
        f"A chave é lida só da variável de ambiente {KEY_VARIABLE}."
    )
    parser.epilog = f"{parser.epilog} {notice}" if parser.epilog else notice


def deepseek_client() -> AIClient:
    """Cliente padrão, com a chave e o endereço lidos do ambiente."""
    from .deepseek import DeepSeekClient  # só aqui: --help não precisa carregar httpx

    options = {"base_url": url} if (url := os.environ.get(URL_VARIABLE, "").strip()) else {}
    return DeepSeekClient(lambda: os.environ.get(KEY_VARIABLE, "").strip(), **options)


def client_or_env(client: AIClient | None) -> AIClient:
    """O cliente recebido ou, sem ele, o do ambiente, que precisa ter a chave definida."""
    if client is None:
        client = deepseek_client()
        require_key(client, f"defina a variável de ambiente {KEY_VARIABLE}.")
    return client


def add_preview(parser: argparse.ArgumentParser) -> None:
    """Acrescenta ``--ver-envio`` e ``--sem-mascara``, que não vale para segredos.

    Com ``--ver-envio``, chame ``show_sending`` e saia antes de ``client_or_env``: a prévia não
    envia nada nem precisa de chave.
    """
    parser.add_argument(
        "--ver-envio",
        action="store_true",
        help="mostra o texto exato que seria enviado, já mascarado, e sai sem enviar",
    )
    parser.add_argument(
        "--sem-mascara",
        action="store_true",
        help="envia dados pessoais (e-mail, CPF, telefone...) como estão; "
        "senhas, chaves e tokens reconhecidos continuam mascarados",
    )


def show_sending(sending: Sending) -> None:
    """Texto na saída padrão, sem mudar nada; o resto no stderr."""
    masked = ", ".join(f"{kind} {count}" for kind, count in sending.masked.items())
    lines = [
        "Prévia: nada foi enviado.",
        f"Mascarados: {masked or 'nenhum'}. Nomes e endereços não são reconhecidos: confira.",
        f"Pedidos: {sending.requests}. Tokens de entrada: cerca de {sending.tokens} (estimativa). "
        "O tamanho da resposta, também cobrada, não pode ser previsto.",
    ]
    if sending.instructions:
        lines.append(f"Instruções enviadas junto:\n{sending.instructions}")
    print("\n".join(lines), file=sys.stderr, flush=True)
    sys.stdout.flush()
    sys.stdout.buffer.write(sending.text.encode("utf-8", errors="replace"))
    sys.stdout.buffer.flush()


def add_confirmation(parser: argparse.ArgumentParser) -> None:
    """Acrescenta ``--sim``. Chame ``confirm_sending(..., yes=args.sim)`` antes de cada envio."""
    parser.add_argument(
        "--sim",
        action="store_true",
        help="envia sem mostrar a prévia nem perguntar; para uso em scripts",
    )


def someone_is_there() -> bool:
    """Há uma pessoa no terminal, que vê a prévia (no stderr) e pode responder."""
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stderr))


def confirm_sending(sending: Sending, *, yes: bool = False, note: str = "") -> None:
    """Mostra no stderr tudo o que vai sair e só volta se a pessoa disser sim.

    ``sending`` precisa vir das mesmas mensagens que serão enviadas. Com ``yes``, volta sem mostrar
    nem perguntar. Sem ``yes`` e sem ninguém no terminal, ou com outra resposta, levanta
    ``SendingRefused``. ``note`` é uma frase a mais logo antes da pergunta, como o custo máximo.
    """
    if yes:
        return
    if not someone_is_there():
        raise SendingRefused(
            "não há quem confirme o envio, e nada foi enviado. Confira com --ver-envio e use --sim."
        )
    masked = ", ".join(f"{kind} {count}" for kind, count in sending.masked.items()) or "nenhum"
    count = "1 pedido" if sending.requests == 1 else f"{sending.requests} pedidos"
    text = (
        f"Instruções que serão enviadas:\n{sending.instructions}\n\n"
        f"Texto que será enviado:\n{sending.text}\n\n"
        f"Mascarados: {masked}. Nomes de pessoas e endereços não são reconhecidos: confira.\n"
        f"{count}, com cerca de {sending.tokens} tokens de entrada (estimativa); a resposta é "
        "cobrada à parte.\n"
    ) + (note and f"{note}\n")
    shown = _HIDDEN.sub(lambda match: f"\\u{ord(match[0]):04x}", text)
    print(f"{shown}Enviar à DeepSeek? [s/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("s", "sim"):
        raise SendingRefused("envio não confirmado; nada foi enviado.")


def show_usage(usage: Usage, model: str | None = None) -> None:
    """Tokens usados e, se ``model`` (o de ``ChatResult.model``) tem preço conhecido, o teto."""
    print(
        f"Tokens: entrada {usage.input_tokens}, saída {usage.output_tokens}, "
        f"total {usage.total_tokens}",
        file=sys.stderr,
    )
    if model and (cost := describe(model, usage)):
        print(cost, file=sys.stderr)
