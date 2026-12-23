"""Verificação pela linha de comando: ``python -m ping.cli https://exemplo.com/saude``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import httpx

from featherbox_kit import cli

from . import logic


def _times(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("use 1 ou mais")
    return value


def _interval(text: str) -> float:
    value = float(text)
    if not logic.MIN_INTERVAL_SECONDS <= value < float("inf"):
        raise argparse.ArgumentTypeError(f"o mínimo é {logic.MIN_INTERVAL_SECONDS:g} segundos")
    return value


def _line(url: str, result: logic.CheckResult, as_json: bool) -> str:
    moment = time.localtime(result.at)
    if as_json:
        record = {
            "endereco": url,
            "no_ar": result.ok,
            "status": result.status,
            "latencia_ms": result.latency_ms,
            "detalhe": result.detail,
            "horario": time.strftime("%Y-%m-%dT%H:%M:%S%z", moment),
        }
        return json.dumps(record, ensure_ascii=False) + "\n"
    state = "no ar" if result.ok else "FALHA"
    latency = "" if result.latency_ms is None else f"  {result.latency_ms} ms"
    return f"{time.strftime('%H:%M:%S', moment)}  {state}  {url}  {result.detail}{latency}\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Envia um GET a cada endereço e mostra situação e latência.",
        epilog="Código de saída: 0 se todos responderam bem em todas as vezes; 1 se algum falhou.",
    )
    parser.add_argument("url", nargs="+", help="endereço http(s); sem esquema, usa https")
    parser.add_argument("--vezes", type=_times, default=1, help="quantas verificações (padrão: 1)")
    parser.add_argument(
        "--intervalo",
        type=_interval,
        default=logic.DEFAULT_INTERVAL_MINUTES * 60.0,
        metavar="SEGUNDOS",
        help=f"pausa entre verificações (padrão: {logic.DEFAULT_INTERVAL_MINUTES * 60}; "
        f"mínimo: {logic.MIN_INTERVAL_SECONDS:g})",
    )
    parser.add_argument("--json", action="store_true", help="um objeto JSON por linha")
    cli.add_output(parser)
    return parser


async def _watch(
    args: argparse.Namespace, urls: list[str], transport: httpx.AsyncBaseTransport | None
) -> dict[str, logic.History]:
    history = {url: logic.History() for url in urls}
    lines = []
    async with logic.open_client(transport) as client:
        async for found in logic.monitor(urls, client, args.vezes, args.intervalo):
            for url, result in found:
                history[url].add(result)
                lines.append(_line(url, result, args.json))
                # Mostra na hora; com --saida, o arquivo só é gravado no fim.
                print(lines[-1], end="", flush=True, file=sys.stderr if args.saida else None)
    if args.saida:
        cli.write_output(args, "".join(lines))
    return history


def main(argv: list[str] | None = None, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """``transport`` troca a rede nos testes."""
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> int:
        cli.check_output(args)
        urls = list(dict.fromkeys(logic.normalize_url(url) for url in args.url))
        history = asyncio.run(_watch(args, urls, transport))
        if args.vezes > 1:
            for url, item in history.items():
                print(
                    f"Disponibilidade: {item.uptime:.0f}% de {item.total}  {url}", file=sys.stderr
                )
        return 0 if all(item.successes == item.total for item in history.values()) else 1

    return cli.run(action, logic.UrlError)


if __name__ == "__main__":
    raise SystemExit(main())
