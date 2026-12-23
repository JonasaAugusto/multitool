"""Imagens em lote pela linha de comando: ``python -m image_batch.cli fotos --largura 1200``."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import saving_to

from . import logic

_DEFAULTS = logic.Options()
_POSITIONS = {
    "inferior-direito": "bottom-right",
    "inferior": "bottom",
    "inferior-esquerdo": "bottom-left",
    "centro": "center",
    "esquerda": "left",
    "direita": "right",
    "superior-esquerdo": "top-left",
    "superior": "top",
    "superior-direito": "top-right",
    "repetida": "tile",
}


def _aspect(text: str) -> tuple[int, int]:
    width, _, height = text.partition(":")
    if not (width.isdecimal() and height.isdecimal()):
        raise argparse.ArgumentTypeError("use largura:altura, como 16:9")
    return int(width), int(height)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Recorta, redimensiona, marca e converte imagens, sem usar a internet. Uma "
        "imagem gera uma imagem; várias geram um ZIP. Os originais nunca são alterados."
    )
    parser.add_argument(
        "entradas", nargs="+", type=Path, help="imagens ou pastas (sem entrar nas subpastas)"
    )
    crop = parser.add_argument_group("recorte").add_mutually_exclusive_group()
    crop.add_argument(
        "--proporcao", type=_aspect, metavar="L:A", help="recorta o centro, como em 16:9"
    )
    crop.add_argument(
        "--bordas",
        type=int,
        nargs=4,
        metavar=("ESQ", "TOPO", "DIR", "BASE"),
        help="pixels a cortar de cada lado",
    )
    size = parser.add_argument_group("tamanho")
    size.add_argument("--largura", type=int, help="largura máxima, em pixels")
    size.add_argument("--altura", type=int, help="altura máxima, em pixels")
    size.add_argument(
        "--exato", action="store_true", help="usa largura e altura exatas; pode distorcer"
    )
    size.add_argument("--percentual", type=int, help="de 1 a 1000, no lugar de largura e altura")
    size.add_argument("--ampliar", action="store_true", help="permite ampliar imagens menores")
    mark = parser.add_argument_group("marca d'água")
    kind = mark.add_mutually_exclusive_group()
    kind.add_argument("--marca", default="", help="texto da marca")
    kind.add_argument("--logo", type=Path, help="imagem usada como marca")
    mark.add_argument(
        "--posicao", choices=_POSITIONS, default="inferior-direito", help="padrão: %(default)s"
    )
    mark.add_argument(
        "--opacidade", type=int, default=_DEFAULTS.opacity, help="%%, de 1 a 100 (%(default)s)"
    )
    mark.add_argument(
        "--tamanho-marca",
        type=int,
        default=_DEFAULTS.size,
        help="%% da largura da imagem, de 1 a 100 (%(default)s)",
    )
    mark.add_argument(
        "--cor", default=_DEFAULTS.color, help="cor do texto, em #RRGGBB (%(default)s)"
    )
    output = parser.add_argument_group("saída")
    output.add_argument(
        "--formato",
        choices=logic.FORMATS,
        help="keep mantém o original; padrão: com uma só imagem, o da extensão de --saida",
    )
    output.add_argument(
        "--qualidade", type=int, default=_DEFAULTS.quality, help="JPEG e WebP (%(default)s)"
    )
    cli.add_output(parser)
    return parser


def _images(entries: list[Path]) -> list[Path]:
    """Imagens pedidas, sem repetição; de cada pasta, as que têm extensão de imagem."""
    found: dict[str, Path] = {}
    for entry in entries:
        paths = [entry]
        if entry.is_dir():
            paths = sorted(
                p
                for p in entry.iterdir()
                if p.suffix.lower().lstrip(".") in logic.IMAGE_TYPES and p.is_file()
            )
        for path in paths:
            found.setdefault(os.path.normcase(path.resolve()), path)
    return list(found.values())


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())


def _extension(path: Path) -> str:
    extension = path.suffix.lower().lstrip(".")
    return {"jpeg": "jpg", "tiff": "tif"}.get(extension, extension)


def _format(args: argparse.Namespace, images: list[Path]) -> str:
    """O pedido em --formato ou, com uma só imagem, o da extensão de --saida."""
    if args.formato or args.saida is None or len(images) != 1:
        return args.formato or "keep"
    wanted = _extension(args.saida)
    if wanted in ("", "zip", _extension(images[0])):
        return "keep"
    if wanted not in logic.FORMATS:
        raise logic.ImageError(f"não é possível converter para .{wanted}; use jpg, png ou webp.")
    return wanted


def _options(args: argparse.Namespace, images: list[Path]) -> logic.Options:
    crop = "aspect" if args.proporcao else "margins" if args.bordas else "none"
    if args.percentual is not None:
        resize = "percent"
    elif args.exato:
        resize = "exact"
    else:
        resize = "none" if args.largura is None and args.altura is None else "fit"
    return logic.Options(
        crop=crop,
        aspect=args.proporcao or _DEFAULTS.aspect,
        margins=tuple(args.bordas or _DEFAULTS.margins),
        resize=resize,
        width=args.largura or 0,
        height=args.altura or 0,
        percent=_DEFAULTS.percent if args.percentual is None else args.percentual,
        upscale=args.ampliar,
        text=args.marca,
        logo=args.logo,
        position=_POSITIONS[args.posicao],
        opacity=args.opacidade,
        size=args.tamanho_marca,
        color=args.cor,
        format=_format(args, images),
        quality=args.qualidade,
    )


def _check_destination(args: argparse.Namespace, images: list[Path]) -> None:
    if args.saida is None:
        return
    originals = [*images, *([args.logo] if args.logo else [])]
    if any(_same_file(args.saida, original) for original in originals):
        raise logic.ImageError(
            f"{args.saida} é um dos arquivos originais, que nunca são sobrescritos. "
            "Escolha outro nome em --saida."
        )
    if len(images) > 1 and args.saida.suffix.lower() != ".zip":
        raise logic.ImageError("várias imagens saem num ZIP; use --saida com a extensão .zip.")
    cli.check_output(args)


def _write(args: argparse.Namespace, result: Path) -> None:
    if args.saida is None:
        with result.open("rb") as source:
            shutil.copyfileobj(source, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        return
    with saving_to(args.saida, replace=args.substituir) as partial:
        if args.saida.suffix.lower() == ".zip" and result.suffix != ".zip":
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as archive:
                archive.write(result, result.name)
        else:
            shutil.copyfile(result, partial)
    print(f"Salvo em {args.saida}", file=sys.stderr)


def _progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r{done} de {total}", end="\n" if done == total else "", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.percentual is not None and (args.exato or args.largura or args.altura):
        parser.error("use --percentual ou largura e altura, não os dois")
    if args.saida is None and sys.stdout.isatty():
        parser.error("o resultado não pode ser mostrado no terminal; use --saida imagens.zip")

    def action() -> int:
        images = _images(args.entradas)
        _check_destination(args, images)
        with tempfile.TemporaryDirectory(prefix="image_batch-") as folder:
            result = logic.run_batch(images, _options(args, images), Path(folder), _progress)
            for error in result.errors:
                print(f"Aviso: {error}", file=sys.stderr)
            if result.path is None:
                return cli.fail("nenhuma imagem pôde ser processada.")
            _write(args, result.path)
        return 0

    return cli.run(action, logic.ImageError)


if __name__ == "__main__":
    raise SystemExit(main())
