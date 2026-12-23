"""Entrada do comando ``featherbox``: subcomandos de console ou, sem eles, o app."""

from __future__ import annotations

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


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["exportar"]:
        from featherbox.export import run  # sem Qt: o app nem é carregado

        return run(args[1:])

    # Decidido antes de carregar o app: um engano não pode abrir a janela nem os dados do usuário.
    if args and (args[0] != "--autoteste" or len(args) > 2):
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
