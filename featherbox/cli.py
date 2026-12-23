"""Entrada do comando ``featherbox``: subcomandos de console ou, sem eles, o app."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["exportar"]:
        from featherbox.export import run  # sem Qt: o app nem é carregado

        return run(args[1:])

    from featherbox.app import main as open_app

    return open_app(args)
