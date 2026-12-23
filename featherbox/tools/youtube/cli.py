"""Download do YouTube pela linha de comando: ``python -m youtube.cli LINK --audio``."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import threading
from concurrent import futures
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import saving_to

from . import logic

_POLL = 0.2  # segundos entre as leituras do andamento


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Baixa um vídeo do YouTube em MP4, ou só o áudio em MP3. Acessa o YouTube "
        "direto deste computador e precisa do ffmpeg.",
        epilog="Baixe apenas o que é seu ou o que você tem permissão de usar.",
    )
    parser.add_argument("link", help="endereço do vídeo")
    parser.add_argument("--audio", action="store_true", help="baixa só o áudio, em MP3")
    parser.add_argument(
        "--qualidade",
        choices=logic.QUALITIES,
        default="melhor",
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
    """Baixa numa thread e mostra o andamento a cada etapa ou 10%. Ctrl+C cancela e espera."""
    status, cancel = logic.Status(), threading.Event()
    shown: tuple = ()
    with futures.ThreadPoolExecutor(1) as pool:
        try:
            future = pool.submit(logic.run, job, folder, cancel=cancel, status=status)
            while True:
                finished = futures.wait([future], _POLL).done
                stage, fraction = status.stage, status.fraction
                if stage and (stage, int(fraction * 10)) != shown:
                    shown = (stage, int(fraction * 10))
                    percent = f" {fraction:.0%}" if fraction else ""
                    print(f"{stage}{percent}", file=sys.stderr, flush=True)
                if finished:
                    return future.result()
        except BaseException:
            cancel.set()
            raise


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
    args = _parser().parse_args(argv)

    def action() -> None:
        logic.parse_url(args.link)
        if not args.saida_pasta.is_dir():
            raise logic.DownloadError(f"A pasta {args.saida_pasta} não existe.")
        job = logic.Job(args.link, logic.AUDIO if args.audio else logic.VIDEO, args.qualidade)
        with tempfile.TemporaryDirectory(prefix="youtube-", ignore_cleanup_errors=True) as work:
            outcome = _download(job, Path(work))
            path = _save(outcome, args.saida_pasta)
        print(logic.describe(outcome), file=sys.stderr)
        print(path)

    return cli.run(action, logic.DownloadError)


if __name__ == "__main__":
    raise SystemExit(main())
