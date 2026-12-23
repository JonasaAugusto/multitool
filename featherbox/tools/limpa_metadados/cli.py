"""Limpador pela linha de comando: ``python -m limpa_metadados.cli limpar foto.jpg --pasta DIR``."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from featherbox_kit import cli
from featherbox_kit.files import FileError, check_destination, same_file, saving_to

from . import logic
from .report import Cancelled, CleanError, Finding, NeedsConsent, Report

_ACCEPT = "Para aceitar, use --aceitar-perda."


def _clean_all(args: argparse.Namespace, sources: list[Path]) -> int:
    """Limpa um por um; o que falhar não impede os outros."""
    if args.saida:
        targets = [args.saida]
    elif args.pasta:
        targets = logic.destinations(sources, args.pasta)
    else:
        targets = [None] * len(sources)
    cancel, stage = threading.Event(), [""]
    results: list[dict[str, Any]] = []

    def work() -> None:
        for number, (source, target) in enumerate(zip(sources, targets, strict=True), start=1):
            stage[0] = f"Limpando {number} de {len(sources)}: {source.name}"
            result: dict[str, Any] = {"arquivo": str(source), "destino": None}
            results.append(result)
            try:
                report = _clean_one(args, source, target, sources, cancel)
            except Cancelled as error:
                result["erro"] = str(error)
                raise
            except NeedsConsent as error:
                result["erro"] = f"{error} {_ACCEPT}"
            except FileExistsError as error:
                result["erro"] = f"{logic.explain(error)} Use --substituir para trocar."
            except (CleanError, FileError, OSError) as error:
                result["erro"] = logic.explain(error)
            else:
                result |= {"destino": target and str(target), **_as_dict(report)}

    try:
        cli.follow(work, cancel, lambda: (stage[0], 0.0), show_zero=False)
    finally:  # também depois de um Ctrl+C: o que já foi salvo precisa aparecer
        _show(args, results)
    return int(any("erro" in result for result in results))


def _clean_one(
    args: argparse.Namespace,
    source: Path,
    target: Path | None,
    sources: list[Path],
    cancel: threading.Event,
) -> Report:
    if target is None:  # só mostrar: a perda da assinatura fica na cópia que será apagada
        with tempfile.TemporaryDirectory(prefix="metadados-") as folder:
            partial = Path(folder) / f"copia{source.suffix}"
            return logic.clean(source, partial, accept_loss=True, cancel=cancel)
    if any(same_file(target, original) for original in sources):
        raise CleanError(f"{target.name} é um dos originais, que nunca são trocados.")
    with saving_to(target, replace=args.substituir) as partial:
        return logic.clean(source, partial, accept_loss=args.aceitar_perda, cancel=cancel)


def _as_dict(report: Report) -> dict[str, Any]:
    def listed(findings: tuple[Finding, ...]) -> list[dict[str, str]]:
        return [{"nome": item.name, "detalhe": item.detail} for item in findings]

    return {
        "tipo": report.kind,
        "removido": listed(report.removed),
        "restou": listed(report.remaining),
        "avisos": list(report.warnings),
    }


def _show(args: argparse.Namespace, results: list[dict[str, Any]]) -> None:
    for result in results:
        if "erro" in result:
            print(f"Erro em {result['arquivo']}: {result['erro']}", file=sys.stderr)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return
    for result in results:
        if "tipo" not in result:
            continue
        print(result["arquivo"])
        removed, left = ("Removido", "Restou") if result["destino"] else ("Sairia", "Ficaria")
        _show_list(removed, result["removido"], "nenhum metadado encontrado")
        _show_list(left, result["restou"], "nada que a ferramenta reconheça")
        for warning in result["avisos"]:
            print(f"  Aviso: {warning}")
        print(f"  Salvo em {result['destino']}" if result["destino"] else "  Nada foi gravado.")


def _show_list(title: str, items: list[dict[str, str]], empty: str) -> None:
    print(f"  {title}:" if items else f"  {title}: {empty}")
    for item in items:
        print(f"    - {item['nome']}" + (f": {item['detalhe']}" if item["detalhe"] else ""))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cria cópias sem metadados de fotos, PDF, Office, áudio e vídeo. Tudo é feito "
        "neste computador, e o original nunca é alterado.",
        epilog="Confira o que restou em cada arquivo: o conteúdo visível não muda.",
    )
    commands = parser.add_subparsers(dest="comando", required=True)
    clean = commands.add_parser(
        "limpar", help="limpa um ou mais arquivos; sem destino, só mostra o que sairia"
    )
    clean.add_argument("arquivos", nargs="+", type=Path, help="arquivos a limpar")
    where = clean.add_mutually_exclusive_group()
    where.add_argument("--pasta", type=Path, help="pasta existente que recebe as cópias")
    where.add_argument("--saida", type=Path, help="arquivo a criar, quando se limpa só um")
    clean.add_argument(
        "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
    )
    clean.add_argument(
        "--aceitar-perda", action="store_true", help="limpa mesmo que a assinatura digital se perca"
    )
    clean.add_argument("--json", action="store_true", help="mostra o relatório em JSON")
    clean.set_defaults(parser=clean)
    return parser


def _unique(paths: list[Path]) -> list[Path]:
    return list({path.resolve(): path for path in paths}.values())


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    sources = _unique(args.arquivos)
    if args.saida and len(sources) > 1:
        args.parser.error("--saida serve para um arquivo só; para vários, use --pasta")
    if args.saida and args.saida.suffix.lower() != sources[0].suffix.lower():
        args.parser.error(f"--saida precisa terminar em {sources[0].suffix}, como o original")
    if args.pasta and not args.pasta.is_dir():
        args.parser.error(f"a pasta {args.pasta} não existe")

    def action() -> int:
        if args.saida and not same_file(args.saida, sources[0]):
            check_destination(args.saida, replace=args.substituir)
        return _clean_all(args, sources)

    return cli.run(action, CleanError)


if __name__ == "__main__":  # a limpeza de PDF abre outro processo, que passa por aqui
    multiprocessing.freeze_support()
    raise SystemExit(main())
