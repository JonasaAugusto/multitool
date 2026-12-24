"""Download do YouTube pela linha de comando: ``python -m youtube.cli LINK --audio``."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import saving_to

from . import logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Baixa um vídeo do YouTube em MP4, ou só o áudio em MP3. Acessa o YouTube "
        "direto deste computador e precisa do ffmpeg.",
        epilog="Baixe apenas o que é seu ou o que você tem permissão de usar.",
    )
    parser.add_argument("link", help="endereço do vídeo")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--audio", action="store_true", help="baixa só o áudio, em MP3")
    kind.add_argument(
        "--som-original",
        action="store_true",
        help="baixa só o som, sem converter (M4A, WebM...), para transcrever ou editar depois; "
        f"vídeos de até {logic.MAX_SOUND_SECONDS // 3600} horas",
    )
    parser.add_argument(
        "--qualidade",
        choices=logic.QUALITIES,
        help="resolução máxima do vídeo (padrão: melhor)",
    )
    parser.add_argument(
        "--saida-pasta",
        type=Path,
        default=Path(),
        metavar="PASTA",
        help="onde salvar, com o título do vídeo como nome; nunca troca um arquivo que já existe "
        "(padrão: a pasta atual)",
    )
    return parser


def _download(job: logic.Job, folder: Path) -> logic.Outcome:
    status, cancel = logic.Status(), threading.Event()
    return cli.follow(
        lambda: logic.run(job, folder, cancel=cancel, status=status),
        cancel,
        lambda: (status.stage, status.fraction),
        show_zero=False,  # nem toda etapa do yt-dlp informa o andamento
    )


def _save(outcome: logic.Outcome, folder: Path) -> Path:
    while True:
        target = logic.free_path(folder, outcome.name)
        try:
            with saving_to(target) as partial:
                shutil.copyfile(outcome.path, partial)
            return target
        except FileExistsError:
            continue  # outro programa criou o arquivo durante a cópia: usa o próximo nome


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.som_original and args.qualidade:
        parser.error("--qualidade vale só para vídeo: não use com --som-original")
    mode = logic.SOUND if args.som_original else logic.AUDIO if args.audio else logic.VIDEO

    def action() -> None:
        logic.parse_url(args.link)
        if not args.saida_pasta.is_dir():
            raise logic.DownloadError(f"A pasta {args.saida_pasta} não existe.")
        job = logic.Job(args.link, mode, args.qualidade or "melhor")
        with tempfile.TemporaryDirectory(prefix="youtube-", ignore_cleanup_errors=True) as work:
            outcome = _download(job, Path(work))
            path = _save(outcome, args.saida_pasta)
        print(logic.describe(outcome), file=sys.stderr)
        print(path)

    return cli.run(action, logic.DownloadError)


if __name__ == "__main__":
    raise SystemExit(main())
