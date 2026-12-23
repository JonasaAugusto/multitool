"""Opções de IA da linha de comando e cliente DeepSeek configurado pelo ambiente.

Separado de ``featherbox_kit.cli`` porque traz httpx à ferramenta que o importa.
"""

from __future__ import annotations

import argparse
import os
import sys

from .ai import AIClient, Usage, require_key

KEY_VARIABLE = "DEEPSEEK_API_KEY"
URL_VARIABLE = "DEEPSEEK_BASE_URL"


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


def show_usage(usage: Usage) -> None:
    print(
        f"Tokens: entrada {usage.input_tokens}, saída {usage.output_tokens}, "
        f"total {usage.total_tokens}",
        file=sys.stderr,
    )
