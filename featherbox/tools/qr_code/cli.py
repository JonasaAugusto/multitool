"""QR Code pela linha de comando: ``python -m qr_code.cli "texto" --saida qr.png``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera um QR Code em PNG ou SVG, sem usar a internet."
    )
    parser.add_argument("texto", help='conteúdo do QR Code; "-" lê da entrada padrão, em UTF-8')
    parser.add_argument(
        "--formato", choices=logic.FORMATS, help="padrão: o da extensão de --saida, ou png"
    )
    parser.add_argument(
        "--correcao", choices=logic.ERROR_LEVELS, default="m", help="correção de erro (padrão: m)"
    )
    parser.add_argument("--tamanho", type=int, default=10, help="pixels por módulo (padrão: 10)")
    parser.add_argument("--margem", type=int, default=4, help="módulos de margem (padrão: 4)")
    parser.add_argument("--cor", default="#000000", help="cor do código, em #RRGGBB")
    parser.add_argument("--fundo", default="#ffffff", help="cor do fundo, em #RRGGBB")
    parser.add_argument("--saida", type=Path, help="arquivo a criar; sem ela, usa a saída padrão")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    return parser


def _read_input() -> str:
    text = sys.stdin.buffer.read().decode("utf-8-sig")
    # O terminal acrescenta uma quebra de linha ao final; ela não faz parte do conteúdo.
    return text.removesuffix("\n").removesuffix("\r")


def _fail(message: str) -> int:
    print(f"Erro: {message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = _parser()
    args = parser.parse_args(argv)
    is_svg = args.saida is not None and args.saida.suffix.lower() == ".svg"
    fmt = args.formato or ("svg" if is_svg else "png")
    if fmt == "png" and args.saida is None and sys.stdout.isatty():
        parser.error("PNG não pode ser mostrado no terminal; use --saida qr.png ou --formato svg")

    try:
        data = logic.generate(
            _read_input() if args.texto == "-" else args.texto,
            fmt=fmt,
            error=args.correcao,
            scale=args.tamanho,
            border=args.margem,
            dark=args.cor,
            light=args.fundo,
        )
        if args.saida is None:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            with args.saida.open("wb" if args.substituir else "xb") as file:
                file.write(data)
            print(f"Salvo em {args.saida}", file=sys.stderr)
    except logic.QrError as error:
        return _fail(str(error))
    except UnicodeError:
        return _fail("o texto não está em UTF-8.")
    except FileExistsError:
        return _fail(f"{args.saida} já existe; use --substituir para trocar.")
    except OSError as error:
        return _fail(f"não foi possível ler ou gravar: {error.strerror or error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
