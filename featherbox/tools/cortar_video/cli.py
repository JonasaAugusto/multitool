"""Corte pela linha de comando.

``python -m cortar_video.cli aula.mp4 --inicio 1:20 --fim 2:05 --saida trecho.mp4``
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from featherbox_kit import cli, media
from featherbox_kit.files import same_file, saving_to

from . import logic


def _time(text: str) -> float:
    try:
        return media.parse_time(text)
    except media.MediaError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Corta um trecho de um vídeo, neste computador, com o ffmpeg instalado. O "
        "original nunca é alterado.",
        epilog="Tempos em segundos, minutos:segundos ou horas:minutos:segundos. Sem --exato, o "
        "corte não recodifica e só pode começar num quadro-chave: use --simular para ver qual.",
    )
    parser.add_argument("arquivo", type=Path, help="vídeo de origem")
    parser.add_argument("--inicio", type=_time, default=0.0, metavar="TEMPO", help="padrão: 0")
    parser.add_argument("--fim", type=_time, metavar="TEMPO", help="padrão: o final do vídeo")
    parser.add_argument(
        "--quadro-chave",
        choices=logic.SNAPS,
        help="onde começar se o início não cair num quadro-chave (padrão: anterior)",
    )
    parser.add_argument(
        "--exato", action="store_true", help="começa no instante pedido, recodificando para MP4"
    )
    parser.add_argument(
        "--placa-de-video",
        action="store_true",
        help="com --exato, recodifica na placa de vídeo, se ela passar num teste: mais rápido, "
        "mas o arquivo costuma sair maior; se ela falhar, o corte é refeito no processador "
        "(padrão: processador)",
    )
    parser.add_argument("--simular", action="store_true", help="só mostra onde o corte ficaria")
    parser.add_argument("--saida", type=Path, help="arquivo a criar")
    parser.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    return parser


def _describe(plan: logic.Plan) -> str:
    def text(time: float | None) -> str:
        return "nenhum" if time is None else media.format_time(time)

    lines = [
        f"Início pedido: {text(plan.asked_start)}",
        f"Início real: {text(plan.start)}",
        f"Fim real: {text(plan.end)}",
        f"Quadro-chave anterior: {text(plan.earlier)}",
        f"Quadro-chave seguinte: {text(plan.later)}",
    ]
    return "\n".join([*lines, *(f"Aviso: {note}" for note in plan.notes)])


def _check_output(args: argparse.Namespace) -> None:
    if same_file(args.saida, args.arquivo):
        raise logic.CutError("O arquivo original nunca é alterado. Escolha outro destino.")
    suffix = ".mp4" if args.exato else args.arquivo.suffix
    if args.saida.suffix.lower() != suffix.lower():
        raise logic.CutError(f"O resultado é um {suffix}: use --saida com essa extensão.")
    cli.check_output(args)


def _run(args: argparse.Namespace) -> None:
    if not args.simular:
        _check_output(args)
    status, cancel = logic.Status("Lendo o vídeo"), threading.Event()

    def state() -> tuple[str, float]:
        return status.stage, status.fraction

    source = cli.follow(
        lambda: logic.open_source(args.arquivo, cancel=cancel), cancel, state, show_zero=False
    )
    end = source.info.duration if args.fim is None else args.fim
    snap = args.quadro_chave or "anterior"
    plan = logic.plan(source, args.inicio, end, exact=args.exato, snap=snap)
    if args.simular:
        print(_describe(plan))
        print("Nada foi gravado.", file=sys.stderr)
        return
    print(_describe(plan), file=sys.stderr, flush=True)  # antes de cortar
    status.stage = ""
    with saving_to(args.saida, replace=args.substituir) as partial:
        result = cli.follow(
            lambda: logic.cut(
                source, plan, partial, status=status, cancel=cancel, gpu=args.placa_de_video
            ),
            cancel,
            state,
            show_zero=False,
        )
    for note in result.notes[len(plan.notes) :]:
        print(f"Aviso: {note}", file=sys.stderr)
    print(f"Salvo em {args.saida} ({media.format_time(result.duration)})", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.saida is None and not args.simular:
        parser.error("informe o arquivo a criar com --saida, ou use --simular")
    if args.exato and args.quadro_chave:
        parser.error("--quadro-chave não se aplica ao corte exato")
    if args.placa_de_video and not args.exato:
        parser.error("--placa-de-video só se aplica ao corte exato: use com --exato")
    return cli.run(lambda: _run(args), logic.CutError)


if __name__ == "__main__":
    raise SystemExit(main())
