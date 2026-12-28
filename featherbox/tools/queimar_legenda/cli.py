"""Legenda gravada na imagem, pela linha de comando.

``python -m queimar_legenda.cli aula.mp4 aula.srt --saida "aula legendada.mp4"``
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
from pathlib import Path

from featherbox_kit import cli, media
from featherbox_kit.files import same_file, saving_to

from . import logic, subtitles


def _time(text: str) -> float:
    try:
        return media.parse_time(text)
    except media.MediaError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _size(text: str) -> float:
    try:
        size = float(text.replace(",", "."))
        subtitles.check_style(logic.DEFAULT_FONT, size, "base")
    except (ValueError, subtitles.SubtitleError):
        raise argparse.ArgumentTypeError("use um número de 2 a 15") from None
    return size


def _font(text: str) -> str:
    try:
        subtitles.check_style(text, 5, "base")
    except subtitles.SubtitleError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return text


def _parser() -> argparse.ArgumentParser:
    default = logic.Style()
    parser = argparse.ArgumentParser(
        description="Grava uma legenda na imagem do vídeo, neste computador, com o ffmpeg "
        "instalado. Os originais nunca são alterados.",
        epilog="A legenda em ASS ou SSA mantém os estilos dela, a menos que se use "
        "--usar-meu-estilo. Nos outros formatos, valem sempre as opções daqui.",
    )
    parser.add_argument("video", type=Path, help="vídeo de origem")
    parser.add_argument("legenda", type=Path, help="legenda .srt, .vtt, .ass ou .ssa")
    parser.add_argument(
        "--fonte",
        type=_font,
        default=default.font,
        metavar="NOME",
        help=f"{default.font}, que acompanha a ferramenta (padrão), ou uma instalada neste "
        "computador",
    )
    parser.add_argument(
        "--tamanho",
        type=_size,
        default=default.size,
        metavar="N",
        help=f"de 2 a 15, em %% do lado menor da imagem (padrão: {default.size})",
    )
    parser.add_argument(
        "--posicao", choices=subtitles.POSITIONS, default=default.position, help="padrão: base"
    )
    parser.add_argument(
        "--usar-meu-estilo",
        action="store_true",
        help="troca fonte, tamanho e posição dos estilos de uma legenda ASS ou SSA",
    )
    parser.add_argument(
        "--qualidade", choices=tuple(logic.QUALITIES), default="alta", help="padrão: alta"
    )
    parser.add_argument(
        "--placa-de-video",
        action="store_true",
        help="codifica o vídeo na placa de vídeo, se ela passar num teste: mais rápido, mas o "
        "arquivo costuma sair maior; se ela falhar, o vídeo é refeito no processador (padrão: "
        "processador)",
    )
    parser.add_argument(
        "--previa", type=_time, metavar="TEMPO", help="só grava a imagem desse instante, em .png"
    )
    parser.add_argument(
        "--saida", type=Path, required=True, help="arquivo a criar: .mp4 ou .mkv; na prévia, .png"
    )
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    return parser


def _check_output(args: argparse.Namespace) -> None:
    if any(same_file(args.saida, source) for source in (args.video, args.legenda)):
        raise logic.BurnError("Os arquivos originais nunca são alterados. Escolha outro destino.")
    accepted = tuple(logic.OUTPUTS) if args.previa is None else (".png",)
    if args.saida.suffix.lower() not in accepted:
        raise logic.BurnError(f"Use --saida com a extensão {' ou '.join(accepted)}.")
    cli.check_output(args)


def _run(args: argparse.Namespace) -> None:
    _check_output(args)
    subtitle = logic.read_subtitle(args.legenda)
    style = logic.Style(args.fonte, args.tamanho, args.posicao, not args.usar_meu_estilo)
    status, cancel = logic.Status(), threading.Event()

    def work(folder: Path, partial: Path) -> tuple[str, ...]:
        if args.previa is None:
            return logic.burn(
                args.video,
                subtitle,
                style,
                partial,
                folder,
                quality=args.qualidade,
                status=status,
                cancel=cancel,
                gpu=args.placa_de_video,
            ).notes
        image, notes = logic.preview(
            args.video, subtitle, style, args.previa, folder, cancel=cancel
        )
        partial.write_bytes(image)
        return notes

    with (
        tempfile.TemporaryDirectory(prefix="queimar-", ignore_cleanup_errors=True) as folder,
        saving_to(args.saida, replace=args.substituir) as partial,
    ):
        notes = cli.follow(
            lambda: work(Path(folder), partial),
            cancel,
            lambda: (status.stage, status.fraction),
            show_zero=False,
        )
    for note in notes:
        print(f"Aviso: {note}", file=sys.stderr)
    print(f"Salvo em {args.saida}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    return cli.run(lambda: _run(args), logic.BurnError)


if __name__ == "__main__":
    raise SystemExit(main())
