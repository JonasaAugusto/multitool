"""Corretor pela linha de comando: ``python -m proofreader.cli texto.md --objetivo README``."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from featherbox_kit.ai import AIClient, AIError, MissingKeyError

from . import logic

KEY_VARIABLE = "DEEPSEEK_API_KEY"
URL_VARIABLE = "DEEPSEEK_BASE_URL"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Corrige ortografia e gramática em português do Brasil.",
        epilog=(
            "Privacidade: o texto e o objetivo são enviados à DeepSeek e saem deste computador. "
            f"A chave é lida só da variável de ambiente {KEY_VARIABLE}."
        ),
    )
    parser.add_argument("arquivo", help='texto em UTF-8; "-" lê da entrada padrão')
    parser.add_argument("--objetivo", default="", help="tipo de texto: README, mensagem formal...")
    parser.add_argument("--modelo", help="modelo da IA (padrão: o do cliente)")
    parser.add_argument("--saida", type=Path, help="arquivo a criar; sem ela, usa a saída padrão")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    parser.add_argument("--mudancas", action="store_true", help="mostra no stderr o que mudou")
    parser.add_argument("--uso", action="store_true", help="mostra no stderr os tokens usados")
    return parser


def deepseek_client() -> AIClient:
    """Cliente padrão, com a chave e o endereço lidos do ambiente."""
    from featherbox_kit.deepseek import DeepSeekClient

    options = {"base_url": url} if (url := os.environ.get(URL_VARIABLE, "").strip()) else {}
    return DeepSeekClient(lambda: os.environ.get(KEY_VARIABLE, ""), **options)


def _read_input(name: str) -> str:
    data = sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
    return data.decode("utf-8-sig").replace("\r\n", "\n")


def _fail(message: str) -> int:
    print(f"Erro: {message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parser().parse_args(argv)
    try:
        # Antes do envio, para não gastar tokens com um resultado que não poderia ser gravado.
        if args.saida is not None and args.saida.exists() and not args.substituir:
            raise FileExistsError
        request = logic.prepare(_read_input(args.arquivo), args.objetivo)
        if client is None:
            if not os.environ.get(KEY_VARIABLE, "").strip():
                raise MissingKeyError(f"defina a variável de ambiente {KEY_VARIABLE}.")
            client = deepseek_client()
        result = asyncio.run(logic.correct(client, args.modelo, request))
        data = f"{result.text}\n".encode("utf-8", errors="replace")
        if args.saida is None:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            with args.saida.open("wb" if args.substituir else "xb") as file:
                file.write(data)
            print(f"Salvo em {args.saida}", file=sys.stderr)
    except (logic.InputError, AIError) as error:
        return _fail(str(error))
    except UnicodeError:
        return _fail("o texto não está em UTF-8.")
    except FileExistsError:
        return _fail(f"{args.saida} já existe; use --substituir para trocar.")
    except OSError as error:
        return _fail(f"não foi possível ler ou gravar: {error.strerror or error}")
    except KeyboardInterrupt:
        return _fail("cancelado.")
    if args.mudancas:
        print(logic.render_changes(result), file=sys.stderr)
    if args.uso:
        usage = result.usage
        print(
            f"Tokens: entrada {usage.input_tokens}, saída {usage.output_tokens}, "
            f"total {usage.total_tokens}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
