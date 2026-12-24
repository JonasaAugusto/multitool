"""Peças comuns das linhas de comando: entrada, saída e erros (só biblioteca padrão).

Uso típico em ``cli.py``::

    def main(argv=None):
        cli.setup_streams()
        args = _parser().parse_args(argv)  # o parser recebeu cli.add_output(parser)

        def action():
            cli.check_output(args)
            cli.write_output(args, logic.convert(cli.read_text(args.arquivo)))

        return cli.run(action, logic.InputError)

As opções de IA ficam em ``featherbox_kit.cli_ai``, para não trazer httpx a quem não usa IA.
"""

from __future__ import annotations

import argparse
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .files import FileError, check_destination, saving_to

_POLL = 0.2  # segundos entre as leituras do andamento
# Comandos do terminal e marcas que invertem a ordem do texto na tela.
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def visible(text: str) -> str:
    r"""Mostra como ``\x1b`` o que o terminal obedeceria em vez de escrever."""
    return _CONTROLS.sub(lambda match: ascii(match[0])[1:-1], text)


def setup_streams() -> None:
    """Saída e erros em UTF-8, também quando redirecionados no Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def add_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--saida", type=Path, help="arquivo a criar; sem ela, usa a saída padrão")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )


def read_bytes(name: str | Path) -> bytes:
    """Conteúdo do arquivo; "-" lê da entrada padrão."""
    return sys.stdin.buffer.read() if str(name) == "-" else Path(name).read_bytes()


def read_text(name: str | Path) -> str:
    r"""Texto em UTF-8, com ou sem BOM; "\r\n" vira "\n". "-" lê da entrada padrão."""
    return read_bytes(name).decode("utf-8-sig").replace("\r\n", "\n")


def check_output(args: argparse.Namespace) -> None:
    """Recusa cedo um destino que não poderia ser gravado: antes de demorar ou gastar tokens."""
    if args.saida is not None:
        check_destination(args.saida, replace=args.substituir)


def write_output(args: argparse.Namespace, data: bytes | str) -> None:
    """Grava em ``--saida`` ou, sem ela, na saída padrão, sempre em UTF-8.

    O texto só muda no terminal, onde passa por ``visible``.
    """
    if isinstance(data, str):
        if args.saida is None and sys.stdout.isatty():
            data = visible(data.replace("\r\n", "\n"))
        data = data.encode("utf-8", errors="replace")
    if args.saida is None:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return
    with saving_to(args.saida, replace=args.substituir) as partial:
        partial.write_bytes(data)
    print(f"Salvo em {args.saida}", file=sys.stderr)


def follow[T](
    function: Callable[[], T],
    cancel: threading.Event,
    state: Callable[[], tuple[str, float]],
    *,
    show_zero: bool = True,
) -> T:
    """Executa ``function`` numa thread, mostra o andamento no stderr e devolve o resultado.

    ``state`` informa (etapa, fração de 0 a 1); uma linha sai a cada etapa nova ou 10%. Etapa vazia
    não aparece. ``show_zero=False`` omite o "0%", para etapas que não medem o andamento.
    Ctrl+C aciona ``cancel``, espera ``function`` parar e segue adiante.
    """
    from concurrent import futures

    shown: tuple = ()
    with futures.ThreadPoolExecutor(1) as pool:
        try:
            future = pool.submit(function)
            while True:
                finished = futures.wait([future], _POLL).done
                stage, fraction = state()
                current = (stage, int(fraction * 10))
                if stage and current != shown:
                    shown = current
                    percent = f" {fraction:.0%}" if fraction or show_zero else ""
                    print(f"{stage}{percent}", file=sys.stderr, flush=True)
                if finished:
                    return future.result()
        except BaseException:
            cancel.set()
            raise


def fail(message: str) -> int:
    """Mostra o erro no stderr e devolve o código de saída."""
    print(f"Erro: {visible(message)}", file=sys.stderr)
    return 1


def run(action: Callable[[], int | None], *expected: type[Exception]) -> int:
    """Executa ``action`` e devolve o código de saída (0 se ela não devolver nada).

    ``expected`` são os erros da ferramenta com mensagem pronta para o usuário. Os de arquivo, de
    codificação e o Ctrl+C já são tratados; qualquer outro é defeito e aparece inteiro.
    """
    try:
        return action() or 0
    except UnicodeError:  # antes dos esperados: é um ValueError, com mensagem em inglês
        return fail("o texto não está em UTF-8.")
    except (FileError, *expected) as error:
        return fail(str(error))
    except FileExistsError as error:
        return fail(f"{error.filename or 'o destino'} já existe; use --substituir para trocar.")
    except OSError as error:
        return fail(f"não foi possível ler ou gravar: {error.strerror or error}")
    except KeyboardInterrupt:
        return fail("cancelado.")
