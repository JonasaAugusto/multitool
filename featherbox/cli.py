"""Entrada do Featherbox: subcomandos de console ou, sem eles, o app.

``main`` atende o comando ``featherbox``; ``window_main``, o ``featherbox-app`` e o
``Featherbox.exe``, que não têm console e por isso mostram a ajuda e os erros numa caixa.
"""

from __future__ import annotations

import contextlib
import ctypes
import io
import multiprocessing
import sys

HELP = """\
Uso: featherbox [comando]

Sem comando, abre a janela do Featherbox.

Comandos:
  exportar <ferramenta> <destino>  copia uma ferramenta para usar em outro projeto
                                   (detalhes: featherbox exportar -h)

Opções:
  -h, --help                       mostra esta ajuda
  --autoteste [pasta]              testa o app com dados temporários e grava o relatório na pasta
"""


def _opens_window(args: list[str]) -> bool:
    return not args or (args[0] == "--autoteste" and len(args) <= 2)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["exportar"]:
        from featherbox.export import run  # sem Qt: o app nem é carregado

        return run(args[1:])

    # Decidido antes de carregar o app: um engano não pode abrir a janela nem os dados do usuário.
    if not _opens_window(args):
        from featherbox_kit.cli import setup_streams

        setup_streams()
        if args[0] in ("-h", "--help"):
            print(HELP, end="")
            return 0
        unknown = args[2] if args[0] == "--autoteste" else args[0]
        print(f"Argumento desconhecido: {unknown}. Ajuda: featherbox -h", file=sys.stderr)
        return 2

    from featherbox.app import main as open_app

    return open_app(args)


def window_main(argv: list[str] | None = None) -> int:
    """Como ``main``, para os programas sem console."""
    multiprocessing.freeze_support()  # no executável, os processos filhos também entram por aqui
    args = list(sys.argv[1:] if argv is None else argv)
    if _opens_window(args) or (sys.stdout and sys.stderr):
        return main(args)
    text = io.StringIO()
    with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
        try:
            code = main(args)
        except SystemExit as stop:  # ajuda ou uso errado de "exportar"
            code = stop.code if isinstance(stop.code, int) else 1
    _show_box(text.getvalue().strip(), error=code != 0)
    return code


def _show_box(text: str, *, error: bool) -> None:
    """Caixa do próprio Windows: não carrega o Qt nem abre os dados."""
    if sys.platform == "win32":
        icon = 0x10 if error else 0x40  # MB_ICONERROR ou MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, text, "Featherbox", icon)
