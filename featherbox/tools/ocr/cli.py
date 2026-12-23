"""Texto de imagens pela linha de comando: ``python -m ocr.cli foto.png --saida texto.txt``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from featherbox_kit import cli

from . import logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lê o texto de fotos, prints e digitalizações, sem usar a internet."
    )
    parser.add_argument(
        "imagens", nargs="+", type=Path, help=f"arquivos: {', '.join(logic.EXTENSIONS)}"
    )
    parser.add_argument(
        "--formato", choices=logic.FORMATS, help="padrão: o da extensão de --saida, ou txt"
    )
    parser.add_argument(
        "--disposicao",
        choices=logic.LAYOUTS,
        default="linhas",
        help="no txt: manter as linhas da imagem ou unir em parágrafos (padrão: linhas)",
    )
    parser.add_argument(
        "--sem-girar",
        action="store_true",
        help="não corrige imagens deitadas ou de cabeça para baixo",
    )
    cli.add_output(parser)
    return parser


class _Progress:
    """Mostra no stderr cada etapa nova."""

    def __init__(self) -> None:
        self._stage = ""

    def __call__(self, status: logic.Status) -> None:
        if status.stage != self._stage:
            self._stage = status.stage
            print(status.stage, file=sys.stderr, flush=True)


def _read(sources: Sequence[Path], auto_rotate: bool) -> list[logic.Document]:
    """Um documento por arquivo, na ordem pedida; o que não pôde ser lido traz o erro."""
    documents: list[logic.Document | None] = []
    valid = []
    for source in sources:
        try:
            logic.validate([source])
        except logic.OcrError as error:
            documents.append(logic.Document(source.name, error=str(error)))
        else:
            documents.append(None)
            valid.append(source)
    read: list[logic.Document] = []
    if valid:
        try:
            read = logic.extract(valid, auto_rotate=auto_rotate, on_status=_Progress())
        except logic.OcrError as error:
            if len(valid) > 1:  # no lote, só uma falha geral chega aqui
                raise
            read = [logic.Document(valid[0].name, error=str(error))]
    pending = iter(read)
    return [next(pending) if document is None else document for document in documents]


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    is_json = args.saida is not None and args.saida.suffix.lower() == ".json"
    fmt = args.formato or ("json" if is_json else "txt")

    def action() -> int:
        cli.check_output(args)
        documents = _read(args.imagens, not args.sem_girar)
        for document in documents:
            if document.error:
                cli.fail(document.error)
        if all(document.error for document in documents):
            return 1
        found, doubtful = logic.statistics(documents)
        if not found:
            print("Nenhum texto foi encontrado.", file=sys.stderr)
        elif doubtful:
            print(f"{doubtful} trecho(s) com baixa confiança: revise.", file=sys.stderr)
        if fmt == "json":
            cli.write_output(args, logic.to_json(documents))
        else:
            cli.write_output(args, logic.to_text(documents, args.disposicao))
        return 0

    return cli.run(action, logic.OcrError)


if __name__ == "__main__":
    raise SystemExit(main())
