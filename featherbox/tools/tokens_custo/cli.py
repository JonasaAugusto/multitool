"""Tokens e custo pela linha de comando: ``python -m tokens_custo.cli contar texto.txt``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from datetime import date
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.download import ModelError, Progress, format_bytes
from featherbox_kit.files import same_file, saving_to

from . import logic, prices, report, vocab

_MAX_PRICES_FILE = 20 * 1024 * 1024
_RATES = {
    "input": "entrada",
    "cache_read": "cache lido",
    "cache_write": "cache gravado",
    "output": "saída",
}
_NETWORK = (
    "O texto nunca sai deste computador. Só dois comandos acessam a internet, e só quando você os "
    "chama: baixar-vocabulario (huggingface.co) e atualizar-precos (models.dev, que não é a página "
    "oficial dos provedores)."
)


def _tokens(text: str) -> int:
    if not (text.isascii() and text.isdecimal() and len(text) <= 12):
        raise argparse.ArgumentTypeError("use um número inteiro, sem sinal nem pontos")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Conta tokens e estima o custo, em dólar, de enviar um texto a cada modelo.",
        epilog=_NETWORK,
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="comando", required=True, metavar="comando")

    def add(name: str, text: str, *, network: str = "") -> argparse.ArgumentParser:
        return commands.add_parser(
            name, help=text, description=text, epilog=network or _NETWORK, allow_abbrev=False
        )

    def add_prices(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--precos",
            type=Path,
            metavar="ARQUIVO",
            help="JSON com os preços alterados (padrão: só a tabela que acompanha a ferramenta)",
        )

    def add_folder(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--modelos-dir",
            type=Path,
            metavar="PASTA",
            help="pasta dos vocabulários (padrão: a do Featherbox, se existir)",
        )

    count = add("contar", "conta os tokens de um texto e estima o custo")
    count.add_argument("arquivo", help='arquivo de texto em UTF-8; "-" lê da entrada padrão')
    count.add_argument(
        "--modelo", action="append", metavar="ID", help="repita para vários (padrão: todos)"
    )
    count.add_argument(
        "--saida-tokens", type=_tokens, default=0, metavar="N", help="tokens de resposta esperados"
    )
    count.add_argument(
        "--cache", type=_tokens, default=0, metavar="N", help="tokens do texto lidos do cache"
    )
    count.add_argument("--json", action="store_true", help="resultado em JSON")
    add_prices(count)
    add_folder(count)
    cli.add_output(count)

    models = add("modelos", "lista os modelos, os preços por 1 milhão de tokens, a fonte e a data")
    models.add_argument("--json", action="store_true", help="resultado em JSON")
    add_prices(models)
    cli.add_output(models)

    download = add(
        "baixar-vocabulario",
        "baixa o vocabulário que permite a contagem exata",
        network="Acessa huggingface.co. Nada do seu texto é enviado.",
    )
    download.add_argument("id", choices=list(vocab.VOCABULARIES), help="vocabulário a baixar")
    add_folder(download)

    update = add(
        "atualizar-precos",
        "mostra as mudanças de preço do models.dev; só grava com --confirmar",
        network=(
            "Baixa cerca de 7 MB de models.dev, que não é a página oficial dos provedores. "
            "Nada do seu texto é enviado."
        ),
    )
    add_prices(update)
    update.add_argument(
        "--confirmar", action="store_true", help="grava as mudanças no arquivo de --precos"
    )
    return parser


def _show(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _load_table(path: Path | None, *, may_be_missing: bool = False) -> prices.PriceTable:
    if path is None or (may_be_missing and not path.exists()):
        return prices.PriceTable.load()
    if not path.is_file():
        raise logic.TokenError(f"O arquivo de preços não existe: {path}")
    if path.stat().st_size > _MAX_PRICES_FILE:
        raise logic.TokenError("O arquivo de preços é grande demais.")
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError) as error:
        raise logic.TokenError(f"O arquivo de preços não é um JSON válido: {path}") from error
    # Vazio ou de outro tipo: load() o trataria como "nada salvo", sem avisar.
    table = prices.PriceTable.load(saved if isinstance(saved, dict) and saved else {"versao": 0})
    for notice in table.notices:
        _show(f"Aviso: {notice}")
    return table


def _price_data(price: prices.Price) -> dict:
    return {
        "faixa": price.band,
        "acima_de": price.above,
        "fonte": price.source,
        "data": price.checked.isoformat(),
        "origem": price.origin,
        "oficial": price.origin == "embutido",
        "nota": price.note,
    }


def _line_data(line: report.Line) -> dict:
    return {
        "modelo": line.model,
        "nome": line.label,
        "tokens": line.count.tokens,
        "exata": line.count.exact,
        "contagem": report.kind_text(line.count).lower(),
        "explicacao": report.explanation(line.count),
        "moeda": "USD",
        "custos": [
            {
                "total_estimado": f"{cost.total:f}",
                "parcelas": {
                    report.PARTS[field]: f"{value:f}" for field, value in cost.parts.items()
                },
                **_price_data(cost.price),
            }
            for cost in line.costs
        ],
        "aviso": line.problem,
    }


def _line_text(line: report.Line, today: date) -> str:
    kind = report.kind_text(line.count).lower()
    rows = [
        line.model if line.label == line.model else f"{line.label} ({line.model})",
        f"  tokens: {report.tokens_text(line.count)} ({kind})",
    ]
    if not line.prices:
        rows.append(f"  custo: {report.UNKNOWN}")
    elif not line.costs:
        rows.append("  custo: não calculado")
    for cost in line.costs:
        total = report.cost_text(line, peak=cost.price.band == "pico")
        rows.append(f"  custo estimado ({report.band_text(cost.price)}): {total}")
        rows.append(f"    {report.origin_text(cost.price, today)}")
    if line.costs and report.cost_text(line, peak=True) == report.UNKNOWN:
        rows.append(f"  custo estimado (pico): {report.UNKNOWN}")
    rows.append(f"  {report.explanation(line.count)}")
    return "\n".join(rows)


def _count(args: argparse.Namespace) -> None:
    if args.saida is not None and args.arquivo != "-" and same_file(args.arquivo, args.saida):
        raise logic.TokenError("--saida aponta para o próprio texto.")
    cli.check_output(args)
    table = _load_table(args.precos)
    text = cli.read_text(args.arquivo)
    models = [table.resolve(m) or m.strip() for m in args.modelo or table.models()]
    folder = args.modelos_dir or logic.default_models_dir()
    lines = [
        report.evaluate(table, model, count, cached=args.cache, output=args.saida_tokens)
        for model, count in logic.count_many(text, models, folder).items()
    ]
    for line in lines:
        if line.problem:
            _show(f"Aviso: {line.model}: {line.problem}")
    if args.json:
        result = json.dumps([_line_data(line) for line in lines], ensure_ascii=False, indent=2)
    else:
        today = date.today()
        blocks = [_line_text(line, today) for line in lines]
        result = "\n\n".join([*blocks, "Custos estimados em dólar (US$), sem conversão."])
    cli.write_output(args, result + "\n")


def _models(args: argparse.Namespace) -> None:
    cli.check_output(args)
    table = _load_table(args.precos)
    today, blocks, data = date.today(), [], []
    for model in table.models():
        found = table.prices(model)
        known = logic.vocabulary_for(model)
        exact = bool(known and known[1])
        kind = "exata, com o vocabulário baixado" if exact else "estimativa"
        blocks += [f"{found[0].label} ({model})", f"  contagem: {kind}"]
        rows = []
        for price in found:
            values = {name: getattr(price, field) for field, name in _RATES.items()}
            rates = "; ".join(f"{name} {report.rate(value)}" for name, value in values.items())
            blocks.append(f"  {report.band_text(price)}: {rates}")
            blocks.append(f"    {report.origin_text(price, today)}")
            texts = {name: None if v is None else f"{v:f}" for name, v in values.items()}
            rows.append(texts | _price_data(price))
        data.append(
            {
                "modelo": model,
                "nome": found[0].label,
                "contagem_exata": exact,
                "moeda": "USD",
                "por_tokens": 1_000_000,
                "precos": rows,
            }
        )
    text = "\n".join([*blocks, "", "Preços em dólar (US$) por 1 milhão de tokens."])
    if args.json:
        text = json.dumps(data, ensure_ascii=False, indent=2)
    cli.write_output(args, text + "\n")


def _download(args: argparse.Namespace) -> None:
    item = vocab.VOCABULARIES[args.id]
    folder = args.modelos_dir or logic.default_models_dir()
    _show(
        f"Vocabulário {item.label}: {format_bytes(item.file.size)}, licença {item.license}.\n"
        f"Origem: {item.source}\nDestino: {vocab.vocabulary_path(folder, item.id)}"
    )
    progress, cancel = Progress(), threading.Event()
    cli.follow(
        lambda: vocab.download(folder, item.id, progress, cancel),
        cancel,
        lambda: (progress.stage, progress.fraction),
    )
    _show("Vocabulário pronto e conferido.")


def _update(args: argparse.Namespace) -> None:
    table = _load_table(args.precos, may_be_missing=True)
    if args.confirmar and table.notices:
        # Gravar por cima apagaria de vez o que não foi entendido.
        raise logic.TokenError("Corrija ou apague o arquivo de preços antes de gravar nele.")
    _show(
        f"Baixando cerca de 7 MB de {prices.UPDATE_URL}, que não é a página oficial dos provedores."
    )
    update = asyncio.run(prices.fetch_updates(table))
    if not update.changes:
        print("Nenhum preço mudou. Nada foi gravado.")
        return
    print("\n".join(update.changes))
    if not args.confirmar:
        _show("Nada foi gravado. Para gravar, repita com --precos ARQUIVO --confirmar.")
        return
    content = json.dumps(update.table.to_dict(), ensure_ascii=False, indent=2) + "\n"
    with saving_to(args.precos, replace=True) as partial:
        partial.write_text(content, encoding="utf-8", newline="\n")
    _show(f"Preços do models.dev, não oficiais, salvos em {args.precos}")


_COMMANDS = {
    "contar": _count,
    "modelos": _models,
    "baixar-vocabulario": _download,
    "atualizar-precos": _update,
}


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if args.comando == "atualizar-precos" and args.confirmar and args.precos is None:
        parser.error("--confirmar precisa de --precos ARQUIVO, onde os preços serão gravados")
    return cli.run(lambda: _COMMANDS[args.comando](args), logic.TokenError, ModelError)


if __name__ == "__main__":
    raise SystemExit(main())
