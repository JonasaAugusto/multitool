"""Renomear em lote pelo terminal: ``python -m renomear_lote.cli PASTA --prefixo "viagem "``."""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import os
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_confirmation,
    add_preview,
    client_or_env,
    confirm_sending,
    show_sending,
    show_usage,
)
from featherbox_kit.data import JsonData
from featherbox_kit.files import same_file
from featherbox_kit.outgoing import sending

from . import apply, names, plan, rules, suggest
from .journal import Batch, Journal, RenameError

_SIDES = {"antes": "before", "depois": "after"}
_CASES = {"minusculas": "lower", "titulo": "title"}
_ACTIONS = ("desfazer", "concluir", "pendente", "limpar_historico")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Renomeia arquivos em lote. Sem --aplicar, só mostra como ficaria. O lote "
        "inteiro muda ou nada muda, nenhum arquivo é substituído e dá para desfazer.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "caminhos", nargs="*", type=Path, metavar="CAMINHO", help="arquivo ou pasta"
    )
    parser.add_argument("--recursivo", action="store_true", help="inclui as subpastas")
    parser.add_argument(
        "--aplicar", action="store_true", help="renomeia, depois de mostrar a prévia"
    )

    group = parser.add_argument_group("nomes novos")
    group.add_argument("--localizar", default="", metavar="TEXTO", help="texto a trocar no nome")
    group.add_argument("--trocar-por", default="", metavar="TEXTO", help="o que entra no lugar")
    group.add_argument(
        "--diferenciar-maiusculas", action="store_true", help="vale para --localizar"
    )
    group.add_argument("--prefixo", default="", metavar="TEXTO")
    group.add_argument("--sufixo", default="", metavar="TEXTO", help="entra antes da extensão")
    group.add_argument("--caixa", choices=_CASES, help="muda as maiúsculas do nome")
    group.add_argument("--numerar", choices=_SIDES, help="põe um número antes ou depois do nome")
    group.add_argument("--inicio", type=_natural, default=1, metavar="N", help="padrão: 1")
    group.add_argument("--digitos", type=_natural, default=3, metavar="N", help="padrão: 3")
    group.add_argument("--data", choices=_SIDES, help="põe a data de modificação no nome")
    group.add_argument("--sem-acentos", action="store_true")
    group.add_argument("--espacos", choices=("-", "_"), help="o que fica no lugar dos espaços")
    group.add_argument(
        "--csv",
        metavar="ARQUIVO",
        help="nomes prontos, com as colunas nome_atual e nome_novo, em vez das regras",
    )
    group.add_argument(
        "--permitir-extensao", action="store_true", help="aceita mudar a extensão (com --csv)"
    )

    group = parser.add_argument_group("nomes sugeridos pela IA")
    group.add_argument(
        "--pedir",
        metavar="TEXTO",
        help="diz à IA como você quer os nomes. Só os nomes dos arquivos são enviados, e ela não "
        "sabe o que há dentro deles. Com --aplicar, a prévia aparece e é preciso digitar sim",
    )
    add_preview(parser)
    add_confirmation(parser)
    add_ai(parser, "com --pedir, os nomes dos arquivos, sem a pasta e sem o conteúdo, e o pedido")

    group = parser.add_argument_group("desfazer e recuperar")
    actions = group.add_mutually_exclusive_group()
    actions.add_argument(
        "--desfazer", action="store_true", help="desfaz o lote interrompido ou, se não há, o último"
    )
    actions.add_argument(
        "--concluir", action="store_true", help="termina um lote que foi interrompido"
    )
    actions.add_argument(
        "--pendente", action="store_true", help="mostra o lote interrompido, sem mudar nada"
    )
    actions.add_argument(
        "--limpar-historico", action="store_true", help="apaga os nomes guardados; não desfaz mais"
    )
    group.add_argument(
        "--so-possivel",
        action="store_true",
        help="com --desfazer: devolve os que puder, mesmo que algum não possa voltar",
    )
    group.add_argument(
        "--historico",
        type=Path,
        metavar="ARQUIVO",
        help="onde ficam os últimos lotes, para desfazer. ATENÇÃO: guarda nomes de pastas e de "
        "arquivos sem cifra (padrão: renomear_lote/historico.json em LOCALAPPDATA)",
    )
    return parser


def _natural(text: str) -> int:
    value = int(text)
    if not 0 <= value <= 999_999:
        raise argparse.ArgumentTypeError("use um número de 0 a 999999")
    return value


def _rules(args: argparse.Namespace) -> rules.Rules:
    return rules.Rules(
        find=args.localizar,
        replace=args.trocar_por,
        match_case=args.diferenciar_maiusculas,
        prefix=args.prefixo,
        suffix=args.sufixo,
        case=_CASES.get(args.caixa, ""),
        number=_SIDES.get(args.numerar, ""),
        start=args.inicio,
        digits=min(args.digitos, 20),
        date=_SIDES.get(args.data, ""),
        strip_accents=args.sem_acentos,
        spaces=args.espacos or "",
    )


def _check(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Combinações que não fazem sentido saem com código 2."""
    action = any(getattr(args, name) for name in _ACTIONS)
    ruled = _rules(args) != rules.Rules(start=args.inicio, digits=min(args.digitos, 20))
    if args.so_possivel and not args.desfazer:
        parser.error("--so-possivel só vale com --desfazer")
    asked = args.pedir is not None
    if (args.ver_envio or args.sem_mascara or args.modelo or args.uso or args.sim) and not asked:
        parser.error("--ver-envio, --sem-mascara, --modelo, --uso e --sim só valem com --pedir")
    if args.ver_envio and args.aplicar:
        parser.error("--ver-envio só mostra; tire o --aplicar")
    if action:
        if args.caminhos or args.aplicar or ruled or args.csv or asked:
            parser.error("desfazer e recuperar não aceitam caminhos nem nomes novos")
    elif not args.caminhos:
        parser.error("informe os arquivos ou a pasta")
    elif [ruled, bool(args.csv), asked].count(True) > 1:
        parser.error("use as regras, --csv ou --pedir, um por vez")
    elif not (ruled or args.csv or asked):
        parser.error("diga como ficam os nomes: use as regras, --csv ou --pedir")


def default_history() -> Path:
    """Onde fica o histórico de quem não escolheu outro lugar. É o mesmo da tela avulsa."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        raise RenameError(
            "LOCALAPPDATA não está definida; use --historico para escolher o arquivo."
        )
    return Path(base) / "renomear_lote" / "historico.json"


def _ask(
    items: Sequence[plan.Item], request: suggest.Request, args: argparse.Namespace, client: AIClient
) -> plan.Plan:
    def step(number: int, total: int) -> None:
        print(f"Pedido {number} de {total}", file=sys.stderr, flush=True)

    found = asyncio.run(suggest.suggest(client, args.modelo, request, on_progress=step))
    if args.uso:
        show_usage(found.usage, found.model)
    for warning in found.warnings:
        print(f"Aviso: {warning}", file=sys.stderr)
    return suggest.review(items, found.names, found.notes)


def _agreed() -> bool:
    """A resposta da IA muda a cada vez: quem usa precisa ver esta prévia antes de renomear."""
    print("Digite sim para renomear como na prévia acima: ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() == "sim"


def _from_csv(name: str, items: Sequence[plan.Item]) -> dict[Path, str]:
    text = cli.read_text(name)
    first = text.partition("\n")[0]
    # O Excel em português separa com ponto e vírgula.
    reader = csv.DictReader(io.StringIO(text), delimiter=";" if ";" in first else ",", strict=True)
    try:
        if not {"nome_atual", "nome_novo"} <= set(reader.fieldnames or ()):
            raise RenameError("O CSV precisa das colunas nome_atual e nome_novo na primeira linha.")
        lines = [(row["nome_atual"], row["nome_novo"]) for row in reader]
    except csv.Error:
        raise RenameError("O CSV está malformado; confira as aspas.") from None
    by_name: dict[str, list[Path]] = {}
    for item in items:
        by_name.setdefault(item.path.name, []).append(item.path)
    wanted: dict[Path, str] = {}
    for old, new in lines:
        found = by_name.get(old or "", [])
        shown = names.visible(old or "")
        if not found:
            raise RenameError(f'O CSV cita "{shown}", que não está entre os arquivos escolhidos.')
        if len(found) > 1:
            raise RenameError(f'Há mais de um arquivo chamado "{shown}"; use uma pasta por vez.')
        if found[0] in wanted:
            raise RenameError(f'O CSV cita "{shown}" mais de uma vez.')
        if new is None:
            raise RenameError(f'No CSV, falta o nome novo de "{shown}".')
        wanted[found[0]] = new
    return wanted


def _show(preview: plan.Plan) -> None:
    folder = None
    for row in preview.rows:
        if row.item.path.parent != folder:
            folder = row.item.path.parent
            print(f"{names.visible(str(folder))}:")
        old, new = names.visible(row.item.path.name), names.visible(row.new_name)
        line = f"  {old}" if row.status == plan.SAME else f"  {old} -> {new}"
        if row.status == plan.BLOCKED:
            line += f"  [bloqueado: {row.reason}]"
        elif row.reason:
            line += f"  [{row.reason}]"
        print(line)
    blocked = sum(row.status == plan.BLOCKED for row in preview.rows)
    print(f"Mudam: {preview.changes}. Bloqueados: {blocked}. Total: {len(preview.rows)}.")


def _show_pending(batch: Batch) -> None:
    print(f"Lote interrompido, de {batch.created.astimezone():%d/%m/%Y %H:%M}:")
    folder = None
    for found in apply.inspect(batch):
        if found.entry.folder != folder:
            folder = found.entry.folder
            print(f"{names.visible(str(folder))}:")
        old, new = names.visible(found.entry.old), names.visible(found.entry.new)
        now = f'agora "{names.visible(found.name)}"' if found.name else "não encontrado"
        print(f"  {old} -> {new}  [{now}]")
    print("Use --desfazer para voltar aos nomes originais ou --concluir para terminar.")


def _follow(stage: str, work: Callable[[threading.Event, apply.Progress], apply.Outcome]) -> int:
    """Executa com andamento e mostra o resultado. Ctrl+C devolve os nomes antes de sair."""
    cancel, fraction, finished = threading.Event(), 0.0, []

    def update(value: float) -> None:
        nonlocal fraction
        fraction = value

    try:
        cli.follow(lambda: finished.append(work(cancel, update)), cancel, lambda: (stage, fraction))
    except KeyboardInterrupt:
        if not finished:
            raise
    (outcome,) = finished
    for name, reason in outcome.failed:
        print(f"  {names.visible(name)}: {reason}", file=sys.stderr)
    if not outcome.complete:
        return cli.fail(outcome.message)
    print(outcome.message)
    return 0


def _recover(args: argparse.Namespace, journal: Journal) -> int:
    pending = journal.pending()
    if args.limpar_historico:
        journal.clear()
        print("Histórico apagado." + (" O lote interrompido foi mantido." if pending else ""))
        return 0
    if args.pendente:
        if pending:
            _show_pending(pending)
        else:
            print("Nenhum lote interrompido.")
        return 0
    if args.concluir:
        if pending is None:
            raise RenameError("Nenhum lote interrompido para concluir.")
        return _follow(
            "Concluindo",
            lambda cancel, update: apply.finish(
                pending, journal, cancel=cancel, on_progress=update
            ),
        )
    batch = pending or journal.last()
    if batch is None:
        raise RenameError("Nenhum lote para desfazer.")
    return _follow(
        "Desfazendo",
        lambda cancel, update: apply.undo(
            batch, journal, only_possible=args.so_possivel, cancel=cancel, on_progress=update
        ),
    )


def _rename(args: argparse.Namespace, client: AIClient | None) -> int:
    items, warnings = plan.collect(args.caminhos, recursive=args.recursivo)
    for warning in warnings:
        print(f"Aviso: {warning}", file=sys.stderr)
    if not items:
        raise RenameError("Nenhum arquivo para renomear.")
    if args.pedir is not None:
        request = suggest.prepare(items, args.pedir, personal=not args.sem_mascara)
        shown = sending(request.conversations, request.protected)
        if args.ver_envio:
            show_sending(shown)
            return 0
        ready = client_or_env(client)
        confirm_sending(shown, yes=args.sim)
        preview = _ask(items, request, args, ready)
    else:
        wanted = _from_csv(args.csv, items) if args.csv else rules.apply_rules(items, _rules(args))
        preview = plan.build(items, wanted, allow_extension=args.permitir_extensao)
    _show(preview)
    if not args.aplicar:
        print("Nada foi renomeado. Use --aplicar para renomear.", file=sys.stderr)
        return 0
    if not preview.ready:
        if preview.changes == 0 and all(row.status == plan.SAME for row in preview.rows):
            print("Não há o que mudar.")
            return 0
        raise RenameError("Há nomes bloqueados. Nada foi renomeado.")
    history = args.historico or default_history()
    for row in preview.rows:
        if row.status == plan.CHANGES and same_file(row.item.path, history):
            raise RenameError("O histórico está entre os arquivos do lote. Nada foi renomeado.")
    if args.pedir is not None and not _agreed():
        print("Nada foi renomeado.", file=sys.stderr)
        return 0
    journal = _journal(history)
    code = _follow(
        "Renomeando",
        lambda cancel, update: apply.rename(preview, journal, cancel=cancel, on_progress=update),
    )
    if code == 0:
        option = f' --historico "{args.historico}"' if args.historico else ""
        print(f"Para voltar atrás, use --desfazer{option}.", file=sys.stderr)
    return code


def _journal(path: Path) -> Journal:
    journal = Journal(JsonData(path))
    if warning := journal.warning():
        print(f"Aviso: {warning}", file=sys.stderr)
    return journal


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    _check(parser, args)

    def action() -> int:
        if any(getattr(args, name) for name in _ACTIONS):
            return _recover(args, _journal(args.historico or default_history()))
        return _rename(args, client)

    return cli.run(action, RenameError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
