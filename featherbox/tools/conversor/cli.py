"""Conversor pela linha de comando: ``python -m conversor.cli a.png --para pdf --saida a.pdf``."""

from __future__ import annotations

import argparse
import multiprocessing
import shutil
import sys
import tempfile
import threading
from concurrent import futures
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import saving_to

from . import formats, logic

_POLL = 0.2  # segundos entre as leituras do andamento


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Converte ou reduz áudio, vídeo, imagens e documentos, neste computador. "
        "Áudio e vídeo precisam do ffmpeg instalado."
    )
    parser.add_argument("arquivos", nargs="*", type=Path, help="um ou mais arquivos de entrada")
    parser.add_argument(
        "--para",
        type=lambda text: formats.extension(f"a.{text}"),
        choices=formats.ALL_TARGETS,
        metavar="FORMATO",
        help="formato de saída; ao compactar, o padrão é manter o formato quando dá",
    )
    parser.add_argument(
        "--compactar", action="store_true", help="reduz o tamanho; sem ganho, nada é gravado"
    )
    parser.add_argument(
        "--qualidade", choices=formats.QUALITIES, default="media", help="padrão: media"
    )
    parser.add_argument(
        "--lado-maximo",
        type=int,
        default=0,
        metavar="PIXELS",
        help="reduz imagem e vídeo até este lado maior (padrão: manter)",
    )
    parser.add_argument(
        "--separar",
        action="store_true",
        help="várias imagens para PDF: um PDF por imagem, num ZIP, em vez de um só",
    )
    parser.add_argument(
        "--formatos",
        action="store_true",
        help="mostra o que cada entrada pode virar (com --compactar, em que pode ser reduzida)",
    )
    cli.add_output(parser)
    return parser


def _formats(mode: str) -> str:
    known = dict.fromkeys(formats.ALIASES.get(e, e) for e in formats.all_inputs())
    return "".join(f"{e}: {', '.join(formats.targets_for(e, mode))}\n" for e in known)


def _job(args: argparse.Namespace) -> logic.Job:
    mode = "compactar" if args.compactar else "converter"
    target = args.para
    if not target:  # só ao compactar; o primeiro destino é o padrão
        shared = formats.common_targets([formats.extension(p) for p in args.arquivos], mode)
        target = shared[0] if shared else ""
        if not target:
            raise logic.ConversionError("Estes arquivos não têm um formato de saída em comum.")
    return logic.Job(
        tuple(args.arquivos),
        target,
        mode=mode,
        quality=args.qualidade,
        max_side=args.lado_maximo,
        merge=not args.separar,
    )


def _check_extension(output: Path, suffix: str) -> None:
    if formats.extension(output) != suffix.lstrip("."):
        raise logic.ConversionError(
            f"O resultado é um {suffix}: use --saida {output.with_suffix(suffix).name}"
        )


def _convert(job: logic.Job, folder: Path) -> logic.Outcome:
    """Converte numa thread e mostra o andamento a cada etapa ou 10%. Ctrl+C cancela e espera."""
    status, cancel = logic.Status(), threading.Event()
    shown: tuple = ()
    with futures.ThreadPoolExecutor(1) as pool:
        try:
            future = pool.submit(logic.run, job, folder, cancel=cancel, status=status)
            while True:
                finished = futures.wait([future], _POLL).done
                current = (status.stage, int(status.fraction * 10))
                if status.stage and current != shown:
                    shown = current
                    print(f"{status.stage} {status.fraction:.0%}", file=sys.stderr, flush=True)
                if finished:
                    return future.result()
        except BaseException:
            cancel.set()
            raise


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.formatos:
        sys.stdout.write(_formats("compactar" if args.compactar else "converter"))
        return 0
    if not args.arquivos:
        parser.error("informe ao menos um arquivo, ou use --formatos")
    if not args.para and not args.compactar:
        parser.error("informe o formato de saída com --para")
    if args.saida is None and sys.stdout.isatty():
        parser.error("informe o arquivo a criar com --saida")

    def action() -> None:
        job = _job(args)
        logic.validate(job)
        cli.check_output(args)
        single = len(job.sources) == 1 or logic.merges(job)
        # Só a conversão de PDF em imagens descobre no fim se o resultado é um ZIP.
        surprise = formats.extension(job.sources[0]) == "pdf" and job.target in ("png", "jpg")
        if args.saida and not (single and surprise):
            _check_extension(args.saida, f".{job.target}" if single else ".zip")
        with tempfile.TemporaryDirectory(prefix="conversor-", ignore_cleanup_errors=True) as work:
            outcome = _convert(job, Path(work))
            for note in outcome.notes:
                print(note, file=sys.stderr)
            if args.saida is None:
                with outcome.path.open("rb") as result:
                    shutil.copyfileobj(result, sys.stdout.buffer)
                sys.stdout.buffer.flush()
                return
            _check_extension(args.saida, outcome.path.suffix)
            with saving_to(args.saida, replace=args.substituir) as partial:
                shutil.copyfile(outcome.path, partial)
        print(f"{logic.summary(outcome)}\nSalvo em {args.saida}", file=sys.stderr)

    return cli.run(action, logic.ConversionError)


if __name__ == "__main__":  # obrigatório: a conversão roda em outro processo
    multiprocessing.freeze_support()
    raise SystemExit(main())
