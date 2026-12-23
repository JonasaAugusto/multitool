"""Anota uma imagem: ``python -m captura_tela.cli anotar a.png --tarja 9,9,80,20 --saida b.png``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import same_file

from . import logic, render

_FORMATS = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg"}
_AREA = "X,Y,L,A"


def _numbers(value: str, count: int, example: str) -> list[int]:
    try:
        numbers = [int(part) for part in value.split(",")]
    except ValueError:
        numbers = []
    if len(numbers) != count:
        raise argparse.ArgumentTypeError(f"use {example}, em pixels inteiros; veio {value!r}")
    return numbers


def _area(value: str) -> logic.Rect:
    try:
        return logic.Rect(*_numbers(value, 4, _AREA))
    except logic.CaptureError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _points(value: str) -> tuple[int, ...]:
    return tuple(_numbers(value, 4, "X1,Y1,X2,Y2"))


def _placed_text(value: str) -> tuple[int, int, str]:
    example = "X,Y,TEXTO"
    parts = value.split(",", 2)  # o texto pode ter vírgulas
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"use {example}; veio {value!r}")
    x, y = _numbers(",".join(parts[:2]), 2, example)
    return x, y, parts[2]


class _AddItem(argparse.Action):
    """Põe todas as anotações numa lista só: a ordem das opções é a ordem do desenho."""

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        namespace.itens = [*namespace.itens, (option_string, self.const, values)]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Anota imagens e esconde dados com tarja, sem usar a internet."
    )
    commands = parser.add_subparsers(dest="comando", required=True, metavar="COMANDO")
    command = commands.add_parser(
        "anotar",
        help="desenha sobre uma cópia da imagem",
        description="Desenha sobre uma cópia da imagem. As opções de desenho podem se repetir e "
        "são aplicadas na ordem em que aparecem. Medidas em pixels, a partir do canto superior "
        "esquerdo. O resultado não leva camadas nem metadados do original.",
    )
    command.set_defaults(itens=[])
    command.add_argument("imagem", metavar="IMAGEM", help='arquivo de imagem; "-" lê da entrada')
    command.add_argument(
        "--cortar",
        type=_area,
        metavar=_AREA,
        help="fica só com esta área, antes de tudo: as outras medidas contam a partir dela",
    )
    drawing = command.add_argument_group("desenho")

    def add(option: str, kind: str, parse, metavar: str, text: str) -> None:
        drawing.add_argument(
            option,
            action=_AddItem,
            const=kind,
            type=parse,
            metavar=metavar,
            dest="itens",
            help=text,
        )

    add("--tarja", "tarja", _area, _AREA, "cobre a área de preto, sem volta")
    add("--retangulo", "retangulo", _area, _AREA, "contorno de um retângulo")
    add("--elipse", "elipse", _area, _AREA, "contorno de uma elipse")
    add("--seta", "seta", _points, "X1,Y1,X2,Y2", "seta com a ponta no segundo ponto")
    add("--texto", "texto", _placed_text, "X,Y,TEXTO", "texto, que pode ter vírgulas")
    style = command.add_argument_group("estilo, para o desenho inteiro")
    style.add_argument(
        "--cor",
        default=logic.DEFAULT_COLOR,
        help="cor de setas, formas e textos, em #rrggbb (%(default)s); a tarja é sempre preta",
    )
    style.add_argument("--espessura", type=int, default=4, help="de 1 a 64 (%(default)s)")
    style.add_argument("--tamanho-texto", type=int, default=28, help="de 8 a 400 (%(default)s)")
    output = command.add_argument_group("saída, em .png ou .jpg; sem --saida, sai em PNG")
    cli.add_output(output)
    command.set_defaults(erro=command.error)
    return parser


def _read(name: str) -> bytes:
    """Lê até o limite da ferramenta e um byte a mais, que basta para ``load`` recusar o resto."""
    if name == "-":
        return sys.stdin.buffer.read(render.MAX_BYTES + 1)
    with Path(name).open("rb") as source:
        return source.read(render.MAX_BYTES + 1)


def _items(args: argparse.Namespace, width: int, height: int) -> list[object]:
    """Anotações pedidas. Recusa a que não apareceria: na tarja, o dado ficaria exposto."""
    if len(args.itens) > logic.MAX_ITEMS:
        raise logic.CaptureError(f"O print aceita até {logic.MAX_ITEMS} anotações.")
    items: list[object] = []
    for option, kind, value in args.itens:
        if kind == "tarja":
            item = logic.Redaction(value)
        elif kind == "seta":
            item = logic.Arrow(*value, color=args.cor, width=args.espessura)
        elif kind == "texto":
            item = logic.Text(*value, color=args.cor, size=args.tamanho_texto)
        else:
            item = logic.Shape(kind, value, color=args.cor, width=args.espessura)
        if isinstance(value, logic.Rect):
            inside = value.clipped(width, height) is not None
        else:
            points = [value[:2]] if kind == "texto" else [value[:2], value[2:]]
            inside = all(0 <= x < width and 0 <= y < height for x, y in points)
        if not inside:
            raise logic.CaptureError(f"{option} está fora da imagem, que tem {width} x {height}.")
        items.append(item)
    return items


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    if not args.itens and args.cortar is None:
        args.erro("escolha pelo menos uma anotação ou --cortar")
    if args.saida is None:
        if sys.stdout.isatty():
            args.erro("a imagem não pode ser mostrada no terminal; use --saida imagem.png")
        fmt = "png"
    else:
        fmt = _FORMATS.get(args.saida.suffix.lower(), "")
        if not fmt:
            args.erro("--saida deve terminar em .png, .jpg ou .jpeg")

    def action() -> None:
        if args.saida is not None and args.imagem != "-" and same_file(args.saida, args.imagem):
            raise logic.CaptureError(
                "--saida é a própria imagem, que nunca é sobrescrita. Escolha outro nome."
            )
        cli.check_output(args)
        image = render.load(_read(args.imagem))
        if args.cortar is not None:
            image = render.crop(image, args.cortar)
        image = render.render(image, _items(args, *image.size))
        cli.write_output(args, render.encode(image, fmt))

    return cli.run(action, logic.CaptureError)


if __name__ == "__main__":
    raise SystemExit(main())
